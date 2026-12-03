#!/usr/bin/env python3
"""Score the eastbound GPS/IMU LQR trial offline. Author J.C. Vaught."""

import argparse
import csv
import math
import statistics
from bisect import bisect_left
from pathlib import Path

from run_experiment import settling_time, write_json


def read_rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def flag(value):
    return value.lower() in {"1", "true"}


def score(run):
    feedback = read_rows(run / "sensor_trace.csv")
    ready = [row for row in feedback if flag(row["ready"])]
    truth = [
        {key: float(value) for key, value in row.items()}
        for row in read_rows(run / "trace.csv")
    ]
    if not ready or not truth:
        raise ValueError(
            "The trial needs both active feedback and simulator reference samples"
        )

    # The navigation reference is at the hull center of mass. The simulator
    # trace uses the base link origin. Shift both into the same planar frame.
    for row in truth:
        yaw = row["yaw_rad"]
        row["cross_track_m"] = (
            row["y_m"] + 0.009952 * math.sin(yaw) + 0.000383 * math.cos(yaw)
        )
        row["surge_m_s"] = row["u_m_s"] - 0.000383 * row["r_rad_s"]

    times = [row["time_s"] for row in truth]
    start = float(ready[0]["time_s"])
    active_truth = truth[bisect_left(times, start) :]
    cross_track = [row["cross_track_m"] for row in active_truth]
    speed = [row["surge_m_s"] for row in active_truth]
    error_y, error_u = [], []
    for row in ready:
        stamp = float(row["time_s"])
        later = min(bisect_left(times, stamp), len(times) - 1)
        earlier = max(0, later - 1)
        index = min((earlier, later), key=lambda i: abs(times[i] - stamp))
        reference = truth[index]
        error_y.append(float(row["e_y_m"]) - reference["cross_track_m"])
        error_u.append(float(row["delta_u_m_s"]) + 1 - reference["surge_m_s"])

    saturated_ticks = sum(flag(row["saturated"]) for row in ready)
    applied = [
        row[f"{side}_applied_n"] for row in truth for side in ("port", "starboard")
    ]
    return {
        "duration_s": times[-1],
        "first_ready_s": start,
        "control_ticks": len(feedback),
        "ready_control_ticks": len(ready),
        "saturated_control_ticks": saturated_ticks,
        "initial_cross_track_m": truth[0]["cross_track_m"],
        "final_cross_track_m": cross_track[-1],
        "max_absolute_cross_track_m": max(map(abs, cross_track)),
        "final_surge_m_s": speed[-1],
        "min_applied_thrust_n": min(applied),
        "max_applied_thrust_n": max(applied),
        "cross_track_band_m": 0.10,
        "cross_track_settling_after_ready_s": settling_time(
            active_truth, list(map(abs, cross_track)), 0.10
        ),
        "surge_band_m_s": 0.05,
        "surge_settling_after_ready_s": settling_time(
            active_truth, [abs(value - 1) for value in speed], 0.05
        ),
        "cross_track_estimate_rms_error_m": math.sqrt(
            statistics.mean(e**2 for e in error_y)
        ),
        "surge_estimate_rms_error_m_s": math.sqrt(
            statistics.mean(e**2 for e in error_u)
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    output = args.run / "metrics.json"
    write_json(output, score(args.run))
    print(output.read_text(), end="")
