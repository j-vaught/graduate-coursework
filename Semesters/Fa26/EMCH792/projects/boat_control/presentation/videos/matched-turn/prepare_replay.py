"""Prepare a time-synchronized first-corner close-up from two logged trajectories."""

import bisect
import csv
import json
import math
import sys
from pathlib import Path

source_dir, work_dir = map(Path, sys.argv[1:])
manifest = json.loads((source_dir / "manifest.json").read_text())
start, corner, next_point = manifest["waypoints"][:3]


def unit(dx, dy):
    length = math.hypot(dx, dy)
    return dx / length, dy / length


tx, ty = unit(corner[0] - start[0], corner[1] - start[1])


def local(point):
    dx, dy = point[0] - corner[0], point[1] - corner[1]
    return tx * dx + ty * dy, -ty * dx + tx * dy


plan = list(map(local, (start, corner, next_point)))
ox, oy = unit(*plan[2])
arms = {name: [] for name in ("ppo", "mpc")}
with (source_dir / "trajectory.csv").open() as handle:
    for row in csv.DictReader(handle):
        name = row["controller"].lower()
        if name in arms:
            x, y = local((float(row["x_m"]), float(row["y_m"])))
            yaw = float(row["yaw_rad"]) - math.atan2(ty, tx)
            arms[name].append((float(row["time_s"]), x, y, yaw))

entries, exits = [], []
for points in arms.values():
    points.sort()
    # The time window includes both boats from 2 m before to 2 m after this turn.
    # Stop the search at the first exit to exclude any later survey passes.
    enters = next(i for i, (_, x, y, _) in enumerate(points) if x >= -2)
    leaves = next(
        i
        for i in range(enters, len(points))
        if points[i][1] * ox + points[i][2] * oy >= 2
    )
    entries.append(points[max(0, enters - 1)][0])
    exits.append(points[leaves][0])
begin, end = math.floor(min(entries) * 2) / 2, math.ceil(max(exits) * 2) / 2
fps, rate = 20, 2
times = [begin + i * rate / fps for i in range(round((end - begin) * fps / rate) + 1)]


def resample(points):
    result = []
    time_column = [p[0] for p in points]
    assert time_column[0] <= begin < end <= time_column[-1]
    for t in times:
        i = min(max(1, bisect.bisect_left(time_column, t)), len(points) - 1)
        a, b = points[i - 1], points[i]
        w = (t - a[0]) / (b[0] - a[0])
        x, y = (a[j] + w * (b[j] - a[j]) for j in (1, 2))
        yaw = a[3] + w * math.remainder(b[3] - a[3], 2 * math.pi)
        result.append([x, y, math.cos(yaw), math.sin(yaw)])
    return result


tracks = {name: resample(points) for name, points in arms.items()}
positions = [p for track in tracks.values() for p in track] + [[0, 0]]
bounds = [(min(p[i] for p in positions), max(p[i] for p in positions)) for i in (0, 1)]
span = math.ceil((max(hi - lo for lo, hi in bounds) + 0.65) * 2) / 2
limits = []
for lo, hi in bounds:
    midpoint = (lo + hi) / 2
    limits.append([midpoint - span / 2, midpoint + span / 2])
common = dict(
    window_s=[begin, end],
    fps=fps,
    playback_rate=rate,
    frame_count=len(times),
    x_limits_m=limits[0],
    y_limits_m=limits[1],
)
work_dir.mkdir(exist_ok=True, parents=True)
(work_dir / "render-data.json").write_text(
    json.dumps(dict(**common, plan=plan, tracks=tracks))
)
print(json.dumps(common))
