#!/usr/bin/env python3
"""Run a configured open-loop Gazebo experiment. Author J.C. Vaught."""

import argparse
import csv
import hashlib
import itertools
import json
import math
import os
import re
import socket
import statistics
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
COURSE_ROOT = ROOT.parent.parent
GAZEBO_ROOT = COURSE_ROOT / "gazebo"
CALM_WORLD = GAZEBO_ROOT / "worlds" / "blueboat_calm.sdf"
WAVES_WORLD = GAZEBO_ROOT / "worlds" / "blueboat_waves.sdf"
BASE_WORLD = CALM_WORLD
RUNS = ROOT / "runs"


def gazebo_command():
    """Return the installed Gazebo command, allowing a site wrapper via env."""
    return [os.environ.get("BLUEBOAT_GZ_EXECUTABLE", "gz"), "sim"]


def gazebo_environment(output, partition):
    """Resolve the adjacent course model/plugin tree without fixed host paths."""
    env = {
        **os.environ,
        "BLUEBOAT_RUN_DIR": str(output),
        "BLUEBOAT_PARTITION": partition,
        "GZ_PARTITION": partition,
    }
    resource_path = [str(GAZEBO_ROOT / "models")]
    if env.get("GZ_SIM_RESOURCE_PATH"):
        resource_path.append(env["GZ_SIM_RESOURCE_PATH"])
    env["GZ_SIM_RESOURCE_PATH"] = os.pathsep.join(resource_path)
    plugin_dirs = []
    if env.get("BLUEBOAT_PLUGIN_DIR"):
        plugin_dirs.append(env["BLUEBOAT_PLUGIN_DIR"])
    else:
        plugin_dirs.append(str(GAZEBO_ROOT / "build"))
    if env.get("BLUEBOAT_VRX_PLUGIN_DIR"):
        plugin_dirs.append(env["BLUEBOAT_VRX_PLUGIN_DIR"])
    if env.get("GZ_SIM_SYSTEM_PLUGIN_PATH"):
        plugin_dirs.append(env["GZ_SIM_SYSTEM_PLUGIN_PATH"])
    env["GZ_SIM_SYSTEM_PLUGIN_PATH"] = os.pathsep.join(plugin_dirs)
    return env


def require_element(parent, path):
    element = parent.find(path)
    if element is None:
        raise ValueError(f"Base world is missing {path}")
    return element


def create_world(settings, output):
    wave = settings.get("wave_settings")
    base_world = WAVES_WORLD if wave is not None else CALM_WORLD
    tree = ET.parse(base_world)
    world = require_element(tree.getroot(), "world")
    boat = require_element(world, "model[@name='blueboat_a']")
    require_element(boat, "pose").text = " ".join(
        map(str, settings["initial_pose_xyz_rpy"])
    )
    require_element(world, "physics/max_step_size").text = str(settings["step_size_s"])

    # The adjacent course release supplies matched calm and wave worlds. Apply
    # the archived PMS values to both the hydrodynamic and visual wavefields.
    for plugin in world.findall("plugin"):
        if plugin.get("name") in {
            "vrx::PublisherPlugin",
            "gz::sim::systems::Sensors",
            "gz::sim::systems::Imu",
            "gz::sim::systems::NavSat",
        }:
            world.remove(plugin)
    if wave is not None:
        full_wave = {
            "model": "PMS",
            "period": wave["period"],
            "number": 3,
            "scale": 1.1,
            "gain": wave["gain"],
            "direction": wave["direction"],
            "angle": 0.4,
            "tau": 2.0,
            "amplitude": 0.0,
            "steepness": wave["steepness"],
        }
        wave_nodes = world.findall(".//wavefield/wave")
        if not wave_nodes:
            raise ValueError("The wave world needs hydrodynamic and visual wavefields")
        for wave_node in wave_nodes:
            for field, value in full_wave.items():
                child = wave_node.find(field)
                if child is None:
                    child = ET.SubElement(wave_node, field)
                child.text = str(value)
    for link in boat.findall("link"):
        for sensor in link.findall("sensor"):
            link.remove(sensor)

    # Use deterministic per-step forces in place of transport-driven thrusters.
    for plugin in boat.findall("plugin[@name='gz::sim::systems::Thruster']"):
        boat.remove(plugin)
    for plugin in boat.findall("plugin[@name='blueboat::OpenLoopThrust']"):
        boat.remove(plugin)
    thrust = ET.SubElement(
        boat, "plugin", filename="libOpenLoopThrust.so", name="blueboat::OpenLoopThrust"
    )
    for field, value in settings["thrust"].items():
        ET.SubElement(thrust, field).text = str(value)
    for field, value in settings.get("velocity_seed", {}).items():
        ET.SubElement(thrust, f"velocity_seed_{field}").text = str(value)
    ET.SubElement(thrust, "direct_force").text = "true"
    if settings["experiment"].startswith("coast_15n_"):
        ET.SubElement(thrust, "step_start_schedule").text = "true"
    ET.SubElement(thrust, "trace").text = str((output / "trace.csv").resolve())
    ET.indent(tree, space="  ")
    tree.write(output / "world.sdf", encoding="utf-8", xml_declaration=True)


def read_settings(path):
    settings = json.loads(path.read_text())
    seed = settings.get("velocity_seed")
    measurement = "velocity_seed" if seed is not None else "steady_window_s"
    expected_keys = {
        "experiment",
        "wave_mode",
        "initial_pose_xyz_rpy",
        "step_size_s",
        "duration_s",
        "thrust",
        measurement,
    }
    if "wave_settings" in settings:
        expected_keys.add("wave_settings")
    if set(settings) != expected_keys:
        raise ValueError("Unexpected or missing experiment settings")
    if not re.fullmatch(r"[a-z0-9_]+", settings["experiment"]):
        raise ValueError("Invalid experiment name")
    if settings["wave_mode"] not in {"calm", "low", "higher"}:
        raise ValueError("wave_mode must be calm, low, or higher")
    wave = settings.get("wave_settings")
    if wave is None and settings["wave_mode"] != "calm":
        raise ValueError("Non-calm wave modes require explicit wave settings")
    if wave is not None and set(wave) != {"gain", "direction", "period", "steepness"}:
        raise ValueError(
            "Expected gain, direction, period, and steepness wave settings"
        )
    if wave is not None and not all(math.isfinite(v) for v in wave.values()):
        raise ValueError("Wave settings must be finite")
    if wave is not None and (
        wave["gain"] < 0 or wave["period"] <= 0 or wave["steepness"] < 0
    ):
        raise ValueError(
            "Wave gain and steepness must be nonnegative; period must be positive"
        )
    if wave is not None and (
        (settings["wave_mode"] == "calm" and wave["gain"] != 0)
        or (settings["wave_mode"] != "calm" and wave["gain"] <= 0)
    ):
        raise ValueError("wave_mode must agree with its configured wave gain")
    pose = settings["initial_pose_xyz_rpy"]
    thrust = settings["thrust"]
    if len(pose) != 6 or set(thrust) != {"start_s", "stop_s", "port_n", "starboard_n"}:
        raise ValueError(
            "Expected six pose values and a port/starboard thrust schedule"
        )
    if (
        seed is None
        and settings["experiment"]
        not in {
            "differential_step",
            "differential_pulse",
        }
        and (thrust["port_n"] != thrust["starboard_n"] or thrust["port_n"] <= 0)
    ):
        raise ValueError("Surge-step scoring requires equal positive thrust")
    step, duration = settings["step_size_s"], settings["duration_s"]
    aligned_times = [duration, thrust["start_s"], thrust["stop_s"]]
    if seed is not None:
        if set(seed) != {"time_s", "surge_m_s", "sway_m_s", "yaw_rad_s"}:
            raise ValueError(
                "Expected the seed time and body-frame surge, sway and yaw rates"
            )
        if not all(math.isfinite(value) for value in seed.values()):
            raise ValueError("Velocity seed values must be finite")
        if not 0 < seed["time_s"] < duration:
            raise ValueError("Velocity seed must lie within the run")
        if thrust["port_n"] != 0 or thrust["starboard_n"] != 0:
            raise ValueError("Velocity decay requires both thrusters off")
        aligned_times.append(seed["time_s"])
    elif not settings["experiment"].startswith("coast_15n_"):
        window = settings["steady_window_s"]
        if not 0 < window <= thrust["stop_s"] - thrust["start_s"]:
            raise ValueError("Invalid steady-state window")
    if not all(math.isfinite(v) for v in [*pose, *thrust.values(), step, duration]):
        raise ValueError("Numeric settings must be finite")
    if not 0 < step <= 0.01:
        raise ValueError("Invalid simulation step")
    if not 0 <= thrust["start_s"] < thrust["stop_s"] <= duration:
        raise ValueError("Thrust interval must lie within the run")
    if settings["experiment"].startswith("coast_15n_") and thrust["stop_s"] >= duration:
        raise ValueError("Coast pulse requires a post-cutoff coast interval")
    if settings["experiment"] == "differential_pulse" and thrust["stop_s"] >= duration:
        raise ValueError("Pulse experiment requires a post-cutoff interval")
    for value in aligned_times:
        if not math.isclose(value / step, round(value / step), abs_tol=1e-7, rel_tol=0):
            raise ValueError(
                "Run, thrust, and seed times must align with the simulation step"
            )
    return settings


def next_run(root):
    root.mkdir(parents=True, exist_ok=True)
    for number in itertools.count(1):
        output = root / f"run_{number:03}"
        try:
            output.mkdir()
        except FileExistsError:
            continue
        return output


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def provenance(config, settings, output, command):
    version_run = subprocess.run(
        gazebo_command() + ["--versions"], capture_output=True, text=True, check=False
    )
    version = (version_run.stdout or version_run.stderr).strip() or "unreported"
    inputs = [
        Path(__file__).resolve(),
        BASE_WORLD,
        GAZEBO_ROOT / "plugins/OpenLoopThrust.cc",
        GAZEBO_ROOT / "plugins/CMakeLists.txt",
        GAZEBO_ROOT / "build/libOpenLoopThrust.so",
    ]
    if config.is_relative_to(ROOT):
        inputs.append(config)
    digests = {
        str(path.relative_to(COURSE_ROOT)): file_digest(path)
        for path in inputs
        if path.is_file()
    }
    write_json(
        output / "provenance.json",
        {
            "utc_started": datetime.now(UTC).isoformat(),
            "host": socket.gethostname(),
            "gazebo_sim_version": version,
            "git_commit": None,
            "input_sha256": digests,
            "settings_sha256": file_digest(output / "settings.json"),
            "world_sha256": file_digest(output / "world.sdf"),
            "command": command,
            "force_model": "Ideal signed force at each Gazebo propeller link origin",
            "wave_settings_effective": (
                {
                    **settings["wave_settings"],
                    "model": "PMS",
                    "number": 3,
                    "scale": 1.1,
                    "angle": 0.4,
                    "tau": 2.0,
                    "amplitude": 0.0,
                    "initialization": "direct SDF in PolyhedraBuoyancyDrag",
                }
                if "wave_settings" in settings
                else "flat-water buoyancy; wavefield disabled"
            ),
            "initial_velocity": (
                "At rest on spawn, then one body-frame velocity seed after warmup"
                if "velocity_seed" in settings
                else "At rest on spawn"
            ),
            "sensors": "Disabled for this ground-truth experiment",
        },
    )


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def settling_time(rows, values, threshold):
    # Search backward so any later excursion restarts the settling clock.
    for index in range(len(values) - 1, -1, -1):
        if values[index] >= threshold:
            if index + 1 == len(values):
                return None
            return round(rows[index + 1]["time_s"] - rows[0]["time_s"], 9)
    return 0.0


def measure_coast(rows):
    planar_speed = [math.hypot(row["u_m_s"], row["v_m_s"]) for row in rows]
    yaw_rate = [abs(row["r_rad_s"]) for row in rows]
    return {
        "planar_speed_threshold_m_s": 0.05,
        "abs_yaw_rate_threshold_rad_s": 0.02,
        "planar_speed_settling_s": settling_time(rows, planar_speed, 0.05),
        "yaw_rate_settling_s": settling_time(rows, yaw_rate, 0.02),
    }


def measure_pulse(rows, active, cutoff, step):
    coast = [row for row in rows if row["time_s"] >= cutoff]
    settling = measure_coast(coast)

    heading = sum(
        math.remainder(b["yaw_rad"] - a["yaw_rad"], math.tau)
        for a, b in itertools.pairwise([*active, *coast])
    )
    return {
        "samples": len(rows),
        "thrust_duration_s": len(active) * step,
        "cutoff_s": cutoff,
        "applied_port_n": active[0]["port_applied_n"],
        "applied_starboard_n": active[0]["starboard_applied_n"],
        "planar_speed_threshold_m_s": settling["planar_speed_threshold_m_s"],
        "abs_yaw_rate_threshold_rad_s": settling["abs_yaw_rate_threshold_rad_s"],
        "planar_speed_settling_after_cutoff_s": settling["planar_speed_settling_s"],
        "yaw_rate_settling_after_cutoff_s": settling["yaw_rate_settling_s"],
        "peak_planar_speed_m_s": max(
            math.hypot(row["u_m_s"], row["v_m_s"]) for row in rows
        ),
        "peak_abs_yaw_rate_rad_s": max(abs(row["r_rad_s"]) for row in rows),
        "heading_change_deg": math.degrees(heading),
        "end_x_m": rows[-1]["x_m"],
        "end_y_m": rows[-1]["y_m"],
    }


def measure_decay(rows, seed):
    coast = [row for row in rows if row["time_s"] >= seed["time_s"]]
    initial, final = coast[0], coast[-1]
    if not math.isclose(initial["time_s"], seed["time_s"], abs_tol=1e-9):
        raise RuntimeError("Simulation trace is missing the seed sample")
    targets = {
        "u_m_s": seed["surge_m_s"],
        "v_m_s": seed["sway_m_s"],
        "w_m_s": 0,
        "p_rad_s": 0,
        "q_rad_s": 0,
        "r_rad_s": seed["yaw_rad_s"],
    }
    measured = {field: initial[field] for field in targets}
    tolerance = 0.02
    for field, target in targets.items():
        if not math.isclose(measured[field], target, rel_tol=0, abs_tol=tolerance):
            raise RuntimeError(f"Unexpected initialized {field}: {measured[field]}")
    heading = sum(
        math.remainder(b["yaw_rad"] - a["yaw_rad"], math.tau)
        for a, b in itertools.pairwise(coast)
    )
    dx = final["x_m"] - initial["x_m"]
    dy = final["y_m"] - initial["y_m"]
    return {
        "samples": len(rows),
        "seed_time_s": initial["time_s"],
        "initial_body_velocity": measured,
        "initial_velocity_abs_tolerance_m_s_or_rad_s": tolerance,
        "applied_port_n": 0,
        "applied_starboard_n": 0,
        **measure_coast(coast),
        "coast_duration_s": final["time_s"] - initial["time_s"],
        "displacement_x_m": dx,
        "displacement_y_m": dy,
        "displacement_m": math.hypot(dx, dy),
        "heading_change_deg": math.degrees(heading),
    }


def measure_experiment(settings, output):
    thrust = settings["thrust"]
    start, stop = thrust["start_s"], thrust["stop_s"]
    with (output / "trace.csv").open(newline="") as stream:
        rows = [{k: float(v) for k, v in row.items()} for row in csv.DictReader(stream)]
    step = settings["step_size_s"]
    if not rows or not math.isclose(
        rows[-1]["time_s"], settings["duration_s"], abs_tol=step / 2
    ):
        raise RuntimeError("Incomplete simulation trace")
    if any(not math.isfinite(value) for row in rows for value in row.values()):
        raise RuntimeError("Non-finite simulation data")
    for index, row in enumerate(rows, start=1):
        t = row["time_s"]
        if not math.isclose(t, index * step, abs_tol=step / 100):
            raise RuntimeError("Simulation trace is missing a time step")
        if settings["experiment"].startswith("coast_15n_"):
            active_step = start < t <= stop
        else:
            active_step = start <= t < stop
        for side in ("port", "starboard"):
            expected = thrust[f"{side}_n"] if active_step else 0
            if row[f"{side}_applied_n"] != expected:
                raise RuntimeError(f"Unexpected {side} force at {t} s")
            if row[f"{side}_request_n"] != expected:
                raise RuntimeError(f"Unexpected {side} thrust request at {t} s")

    if "velocity_seed" in settings:
        return measure_decay(rows, settings["velocity_seed"])
    if settings["experiment"].startswith("coast_15n_"):
        active = [row for row in rows if start < row["time_s"] <= stop]
        tail = [row for row in rows if row["time_s"] >= stop]
        first, last = rows[0], rows[-1]
        coast_start, coast_end = tail[0], tail[-1]
        initial_yaw = settings["initial_pose_xyz_rpy"][5]
        heading = math.remainder(first["yaw_rad"] - initial_yaw, math.tau) + sum(
            math.remainder(b["yaw_rad"] - a["yaw_rad"], math.tau)
            for a, b in itertools.pairwise(rows)
        )
        initial_x, initial_y = settings["initial_pose_xyz_rpy"][:2]
        return {
            "samples": len(rows),
            "thrust_duration_s": len(active) * step,
            "applied_port_n": active[0]["port_applied_n"],
            "applied_starboard_n": active[0]["starboard_applied_n"],
            "peak_planar_speed_m_s": max(
                math.hypot(row["u_m_s"], row["v_m_s"]) for row in rows
            ),
            "end_x_m": last["x_m"],
            "end_y_m": last["y_m"],
            "end_z_m": last["z_m"],
            "displacement_x_m": last["x_m"] - initial_x,
            "displacement_y_m": last["y_m"] - initial_y,
            "displacement_m": math.hypot(
                last["x_m"] - initial_x, last["y_m"] - initial_y
            ),
            "heading_change_deg": math.degrees(heading),
            "coast_start_x_m": coast_start["x_m"],
            "coast_start_y_m": coast_start["y_m"],
            "coast_end_displacement_x_m": coast_end["x_m"] - coast_start["x_m"],
            "coast_end_displacement_y_m": coast_end["y_m"] - coast_start["y_m"],
            "coast_end_displacement_m": math.hypot(
                coast_end["x_m"] - coast_start["x_m"],
                coast_end["y_m"] - coast_start["y_m"],
            ),
            "coast_heading_change_deg": math.degrees(
                sum(
                    math.remainder(b["yaw_rad"] - a["yaw_rad"], math.tau)
                    for a, b in itertools.pairwise(tail)
                )
            ),
            "peak_abs_yaw_rate_rad_s": max(abs(row["r_rad_s"]) for row in rows),
            "minimum_base_link_z_m": min(row["z_m"] for row in rows),
            "maximum_base_link_z_m": max(row["z_m"] for row in rows),
            "wave_force_indicator": {
                "z_range_m": max(row["z_m"] for row in rows)
                - min(row["z_m"] for row in rows),
                "peak_abs_sway_m_s": max(abs(row["v_m_s"]) for row in rows),
            },
            "trace_state_time_convention": "PostUpdate state at t; applied force for preceding step selected using simulation step start t-dt.",
        }
    active = [row for row in rows if start <= row["time_s"] < stop]
    if settings["experiment"] == "differential_pulse":
        return measure_pulse(rows, active, stop, step)
    tail = [
        row for row in active if row["time_s"] >= stop - settings["steady_window_s"]
    ]
    speeds = [row["u_m_s"] for row in tail]
    final_mean = statistics.mean(speeds)
    span = max(speeds) - min(speeds)
    plateau_tolerance = max(0.02, 0.02 * abs(final_mean))
    plateau_observed = span <= plateau_tolerance
    rise_time = None
    if plateau_observed:
        initial = active[0]["u_m_s"]
        if final_mean > initial:
            t10, t90 = (
                next(
                    row["time_s"]
                    for row in active
                    if row["u_m_s"] >= initial + fraction * (final_mean - initial)
                )
                for fraction in (0.1, 0.9)
            )
            rise_time = t90 - t10
    heading = sum(
        math.remainder(b["yaw_rad"] - a["yaw_rad"], math.tau)
        for a, b in itertools.pairwise(active)
    )
    metrics = {
        "samples": len(rows),
        "thrust_duration_s": len(active) * step,
        "applied_port_n": active[0]["port_applied_n"],
        "applied_starboard_n": active[0]["starboard_applied_n"],
        "peak_surge_m_s": max(row["u_m_s"] for row in active),
        "final_window_mean_surge_m_s": final_mean,
        "final_window_s": settings["steady_window_s"],
        "final_window_speed_span_m_s": span,
        "plateau_tolerance_m_s": plateau_tolerance,
        "steady_plateau_observed": plateau_observed,
        "steady_surge_m_s": final_mean if plateau_observed else None,
        "rise_time_10_90_s": rise_time,
        "minimum_base_link_z_m": min(row["z_m"] for row in rows),
        "maximum_base_link_z_m": max(row["z_m"] for row in rows),
        "heading_change_during_thrust_deg": math.degrees(heading),
        "peak_abs_sway_m_s": max(abs(row["v_m_s"]) for row in active),
        "end_x_m": rows[-1]["x_m"],
        "end_y_m": rows[-1]["y_m"],
    }
    if settings["experiment"] == "differential_step":
        mean_yaw = statistics.mean(row["r_rad_s"] for row in tail)
        yaw_span = max(row["r_rad_s"] for row in tail) - min(
            row["r_rad_s"] for row in tail
        )
        mean_speed = statistics.mean(
            math.hypot(row["u_m_s"], row["v_m_s"]) for row in tail
        )
        metrics.update(
            final_window_mean_yaw_rate_rad_s=mean_yaw,
            final_window_yaw_rate_span_rad_s=yaw_span,
            approximate_turn_radius_m=(
                mean_speed / abs(mean_yaw)
                if abs(mean_yaw) > 0.01 and yaw_span <= 0.02 * abs(mean_yaw)
                else None
            ),
        )
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--runs-root", type=Path, default=RUNS)
    args = parser.parse_args()
    config = args.config.resolve()
    settings = read_settings(config)
    output = next_run(args.runs_root.resolve() / settings["experiment"])
    print(f"Run directory: {output}", flush=True)
    write_json(output / "settings.json", settings)
    create_world(settings, output)
    iterations = round(settings["duration_s"] / settings["step_size_s"])
    command = gazebo_command() + [
        "-s",
        "-r",
        "-v",
        "3",
        "--iterations",
        str(iterations),
        str(output / "world.sdf"),
    ]
    provenance(config, settings, output, command)
    env = gazebo_environment(output, f"BLUEBOAT_EXPERIMENT_{os.getpid()}")
    with (output / "gazebo.log").open("w") as log:
        subprocess.run(
            command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, check=True
        )
    metrics = measure_experiment(settings, output)
    write_json(output / "metrics.json", metrics)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
