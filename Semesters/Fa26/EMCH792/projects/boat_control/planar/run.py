from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from _csv import Writer

import numpy as np

from .planar_classic_lqr import make_controller as make_lqr
from .planar_classic_mpc import make_controller as make_mpc
from .planar_classic_pid import make_controller as make_pid
from .planar_route_hydro import ROUTE_FAMILIES, PlanarRouteBatch
from .policy import load_policy

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "configs.json").read_text())
Controller = Callable[[PlanarRouteBatch], np.ndarray]


def square_survey_route(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed ^ 0x5A17)
    length = float(rng.uniform(9.0, 15.0))
    width = float(rng.uniform(4.0, 8.0))
    angle = float(rng.uniform(-math.pi, math.pi))
    reverse = bool(rng.integers(0, 2))
    route = np.asarray(
        (
            (0, 0),
            (length, 0),
            (length, width),
            (0, width),
            (0, 2 * width),
            (length, 2 * width),
            (length, 3 * width),
            (0, 3 * width),
        ),
        dtype=np.float64,
    )
    if reverse:
        route[:, 0] = length - route[:, 0]
    rotation = np.asarray(
        ((math.cos(angle), -math.sin(angle)), (math.sin(angle), math.cos(angle)))
    )
    return route @ rotation.T


def _configure_environment(
    env: PlanarRouteBatch, route: str | np.ndarray, seed: int
) -> None:
    if isinstance(route, str):
        if route == "square_survey":
            points = square_survey_route(seed)
            env.reset(seeds=[seed], families=["survey"], routes=[points])
        elif route in ROUTE_FAMILIES:
            env.reset(seeds=[seed], families=[route])
        else:
            raise ValueError(
                f"route must be one of {(*ROUTE_FAMILIES, 'square_survey')}"
            )
    else:
        points = np.asarray(route, dtype=np.float64)
        env.reset(seeds=[seed], families=["survey"], routes=[points])


class MeasuredPlanarRouteBatch(PlanarRouteBatch):
    """Route tracker whose pose advances only when external measurements arrive."""

    def __init__(self, n_envs: int = 1, **kwargs):
        super().__init__(n_envs, **kwargs)
        self.measured = self.pose.copy()

    def reset(self, indices=None, seeds=None, families=None, routes=None):
        obs = super().reset(indices, seeds, families, routes)
        if hasattr(self, "measured"):
            rows = (
                np.arange(self.n) if indices is None else np.asarray(indices, dtype=int)
            )
            self.measured[rows] = self.pose[rows]
        return obs

    def _integrate(self, commands_n):
        if not np.isfinite(self.measured).all():
            raise ValueError("external measurement must be finite before step")
        self.pose[:] = self.measured


def make_environment(route: str | np.ndarray, seed: int = 0) -> PlanarRouteBatch:
    """Create one hydrodynamic route environment from a family or XY points."""
    env = PlanarRouteBatch(1, seed=seed)
    _configure_environment(env, route, seed)
    return env


def make_measured_environment(
    route: str | np.ndarray, seed: int = 0
) -> MeasuredPlanarRouteBatch:
    """Create a route tracker that ingests externally measured boat motion."""
    env = MeasuredPlanarRouteBatch(1, seed=seed)
    _configure_environment(env, route, seed)
    return env


def set_measurement(
    env: PlanarRouteBatch,
    state: np.ndarray | list[float] | tuple[float, ...],
    next_waypoint: int | None = None,
) -> None:
    """Set external pose [x,y,yaw,u,v,r] before querying a controller."""
    pose = np.asarray(state, dtype=np.float64)
    if pose.shape != (6,) or not np.isfinite(pose).all():
        raise ValueError("state must be six finite values [x,y,yaw,u,v,r]")
    if isinstance(env, MeasuredPlanarRouteBatch):
        env.measured[0] = pose
    else:
        env.pose[0] = pose
    if next_waypoint is not None:
        if not 1 <= int(next_waypoint) < int(env.route_lengths[0]):
            raise ValueError("next_waypoint must index an ordered route vertex")
        env.next_waypoint[0] = int(next_waypoint)


def make_controller(name: str, checkpoint: str | Path | None = None) -> Controller:
    """Build a PPO, LQR, PID, or MPC callback returning normalized thrusts."""
    key = name.lower()
    if key == "ppo":
        weight = (
            Path(checkpoint) if checkpoint is not None else ROOT / CONFIG["checkpoint"]
        )
        model = load_policy(weight)
        return lambda env: model.act(env.obs())
    if key == "lqr":
        return make_lqr(CONFIG["lqr"])
    if key == "pid":
        return make_pid(CONFIG["pid"])
    if key == "mpc":
        return make_mpc(CONFIG["mpc"])
    raise ValueError("controller must be one of ppo, lqr, pid, mpc")


def step(env: PlanarRouteBatch, controller: Controller):
    """Advance the planar model one control interval with controller output."""
    action = np.asarray(controller(env), dtype=np.float32)
    if action.shape != (env.n, 2):
        raise ValueError(f"controller returned {action.shape}; expected {(env.n, 2)}")
    return env.step(np.clip(action, -1.0, 1.0))


def _path_error(point: np.ndarray, route: np.ndarray) -> float:
    minimum = float("inf")
    for start, end in itertools.pairwise(route):
        vector = end - start
        fraction = np.clip(
            np.dot(point - start, vector) / np.dot(vector, vector), 0.0, 1.0
        )
        minimum = min(minimum, float(np.linalg.norm(point - start - fraction * vector)))
    return minimum


def _record(
    writer: Writer,
    case: str,
    controller: str,
    env: PlanarRouteBatch,
    point_index: int,
    command: np.ndarray,
    active_error: float,
) -> None:
    pose = env.pose[0]
    route = env.routes[0, : int(env.route_lengths[0])]
    info = env.info()
    writer.writerow(
        (
            case,
            controller,
            point_index,
            env.elapsed_s[0],
            *pose,
            np.linalg.norm(pose[3:5]),
            command[0],
            command[1],
            env.thrust_n[0, 0],
            env.thrust_n[0, 1],
            active_error,
            _path_error(pose[:2], route),
            info["progress_m"][0],
            info["progress_fraction"][0],
            env.corners_reached[0],
            env.completed[0],
        )
    )


def simulate(
    name: str,
    route: str | np.ndarray,
    seed: int,
    checkpoint: str | Path | None,
    writer: Writer,
    case: str,
) -> dict:
    env = make_environment(route, seed)
    controller = make_controller(name, checkpoint)
    route_points = env.routes[0, : int(env.route_lengths[0])]
    command = np.zeros(2, dtype=np.float32)
    _record(writer, case, name, env, 0, command, 0.0)
    done = False
    ticks = 0
    active_errors: list[float] = []
    nearest_errors: list[float] = []
    distance_squared = 0.0
    distance_traveled = 0.0
    while not done and ticks < 1200:
        _idx, _, _, _, seg_len, along, cross = env._active_geometry()
        active_error_before = float(env._finite_distance(along, cross, seg_len)[0])
        nearest_error_before = _path_error(env.pose[0, :2], route_points)
        active_errors.append(active_error_before)
        nearest_errors.append(nearest_error_before)
        old_xy = env.pose[0, :2].copy()
        command = np.asarray(controller(env), dtype=np.float32)[0]
        _obs, _reward, finished, info = env.step(command[None, :])
        ticks += 1
        moved = float(np.linalg.norm(env.pose[0, :2] - old_xy))
        distance_squared += active_error_before**2 * moved
        distance_traveled += moved
        active_error = float(info["active_segment_distance_m"][0])
        _record(writer, case, name, env, ticks, command, active_error)
        done = bool(finished[0])
    if not done:
        raise RuntimeError("route exceeded the 1,200-tick safety horizon")
    info = env.episode_metrics()
    _idx, _, _, _, seg_len, along, cross = env._active_geometry()
    terminal_active_error = float(env._finite_distance(along, cross, seg_len)[0])
    active_errors.append(terminal_active_error)
    nearest_errors.append(_path_error(env.pose[0, :2], route_points))
    return {
        "case_id": case,
        "controller": name,
        "seed": int(seed),
        "completed": bool(info["completed"][0]),
        "timed_out": bool(info["timed_out"][0]),
        "progress_fraction": float(info["progress_fraction"][0]),
        "route_length_m": float(info["route_length_m"][0]),
        "time_s": float(info["time_s"][0]),
        "active_rms_m": float(np.sqrt(np.mean(np.square(active_errors)))),
        "peak_active_error_m": float(np.max(active_errors)),
        "p95_active_error_m": float(np.percentile(active_errors, 95)),
        "distance_weighted_rms_m": float(
            np.sqrt(distance_squared / max(distance_traveled, 1e-12))
        ),
        "nearest_path_rms_m": float(np.sqrt(np.mean(np.square(nearest_errors)))),
        "distance_traveled_m": distance_traveled,
        "corners_reached": int(info["corners_reached"][0]),
        "final_distance_m": float(np.linalg.norm(env.pose[0, :2] - route_points[-1])),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--route", default="square_survey", choices=(*ROUTE_FAMILIES, "square_survey")
    )
    parser.add_argument("--seed", type=int, default=3003122164)
    parser.add_argument(
        "--controller", choices=("ppo", "lqr", "pid", "mpc", "all"), default="all"
    )
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--output", type=Path, default=Path("planar-results"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    names = (
        ("ppo", "lqr", "pid", "mpc") if args.controller == "all" else (args.controller,)
    )
    trace_path = args.output / "trajectory.csv"
    summaries = []
    with trace_path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            (
                "case_id",
                "controller",
                "point_index",
                "time_s",
                "x_m",
                "y_m",
                "yaw_rad",
                "surge_m_s",
                "sway_m_s",
                "yaw_rate_rad_s",
                "speed_m_s",
                "command_port",
                "command_starboard",
                "port_n",
                "starboard_n",
                "active_error_m",
                "nearest_path_error_m",
                "progress_m",
                "progress_fraction",
                "corners_reached",
                "completed",
            )
        )
        for name in names:
            summaries.append(
                simulate(
                    name,
                    args.route,
                    args.seed,
                    args.checkpoint,
                    writer,
                    f"{args.route}-0000",
                )
            )
    summary_path = args.output / "summary.json"
    summary_path.write_text(json.dumps(summaries, indent=2) + "\n")
    print(json.dumps(summaries, indent=2))


if __name__ == "__main__":
    main()
