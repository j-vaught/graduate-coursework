"""Run a matched controller in headless Gazebo Harmonic. Defaults to the presentation turn."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import select
import shlex
import signal
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from planar.run import make_controller, make_measured_environment, set_measurement


def stop(proc, sig=signal.SIGTERM):
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, sig)
            proc.wait(timeout=7)
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def reply(client, expected, timeout):
    if not select.select([client.stdout], [], [], timeout)[0]:
        raise RuntimeError(f"Timed out waiting for transport {expected}")
    text = client.stdout.readline().strip()
    if text != expected:
        raise RuntimeError(f"Gazebo transport returned {text!r}, expected {expected}")


def state_at(stream, clock, simulator):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        start = stream.tell()
        line = stream.readline()
        if not line or not line.endswith("\n"):
            stream.seek(start)
            if simulator.poll() is not None:
                raise RuntimeError("Gazebo exited while awaiting native measurement")
            time.sleep(0.0015)
            continue
        if line.startswith("time_s"):
            continue
        row = list(map(float, line.split(",")))
        if row[0] > clock + 1e-8:
            raise RuntimeError(f"Unexpected native step {row[0]}, expected {clock}")
        if math.isclose(row[0], clock, rel_tol=0, abs_tol=1e-8):
            return row
    raise RuntimeError(f"Gazebo stopped advancing before t={clock}")


def prepare_world(condition, output, runtime_output, spawn, duration, mesh):
    tree = ET.parse(ROOT / "worlds" / f"blueboat_{condition}.sdf")
    world = tree.getroot().find("world")
    boat = world.find("model[@name='blueboat_a']")
    boat.find(
        "pose"
    ).text = f"{spawn[0]:.17g} {spawn[1]:.17g} -0.182571 0 0 {spawn[2]:.17g}"
    world.find("physics/real_time_factor").text = "0"
    thrust = boat.find("plugin[@name='blueboat::OpenLoopThrust']")
    thrust.find("stop_s").text = str(duration + 1)
    thrust.find("trace").text = str(runtime_output / "force.csv")
    boat.find("plugin[@name='coursework::StateRecorder']/file").text = str(
        runtime_output / "state.csv"
    )
    # Keep physical wave forcing on the hull. The headless trials do not record cameras.
    for element in list(world):
        if (
            element.get("name") in ("overhead_observer", "gz::sim::systems::Sensors")
            or element.find(".//plugin[@name='vrx::WaveVisual']") is not None
        ):
            world.remove(element)
    if mesh is not None:
        link = boat.find("link[@name='base_link']")
        for visual in link.findall("visual"):
            if visual.get("name", "").startswith("course_"):
                link.remove(visual)
        visual = ET.SubElement(link, "visual", name="local_display_mesh")
        ET.SubElement(visual, "pose").text = "0 0 0 1.5707963267948966 0 0"
        mesh_node = ET.SubElement(ET.SubElement(visual, "geometry"), "mesh")
        ET.SubElement(mesh_node, "uri").text = mesh.as_uri()
    tree.write(output / "world.sdf", encoding="utf-8", xml_declaration=True)


def verify_thrust(output, commands, physics_steps):
    with (output / "force.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != physics_steps:
        raise RuntimeError(f"Expected {physics_steps} force samples, found {len(rows)}")
    for i, row in enumerate(rows):
        requested = commands[i // 25]
        for side, target in zip(("port", "starboard"), requested, strict=True):
            if abs(float(row[f"{side}_applied_n"]) - target) > 1e-6:
                raise RuntimeError(f"Unexpected {side} force at physics step {i + 1}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--method", choices=("ppo", "lqr", "pid", "mpc"), required=True)
    parser.add_argument("--condition", choices=("calm", "waves"), default="waves")
    parser.add_argument(
        "--route",
        default=str(ROOT / "presentation-turn.json"),
        help="Planar family name or a JSON file with waypoints, seed and optional launch_yaw_rad",
    )
    parser.add_argument("--seed", type=int, help="Override the route seed")
    parser.add_argument(
        "--duration",
        type=float,
        default=120,
        help="Maximum simulated seconds; stops on finish or timeout",
    )
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument(
        "--output", type=Path, required=True, help="New trial directory"
    )
    parser.add_argument(
        "--mesh", type=Path, help="Optional display GLB path visible inside Gazebo"
    )
    parser.add_argument(
        "--runtime-package",
        type=Path,
        default=ROOT,
        help="Path to gazebo/ inside an optional runtime wrapper",
    )
    parser.add_argument(
        "--runtime-output",
        type=Path,
        help="Trial output mount inside an optional wrapper",
    )
    parser.add_argument(
        "--runtime-python",
        default="python3",
        help="Python with Gazebo Transport 13 bindings",
    )
    args = parser.parse_args()
    if not math.isfinite(args.duration) or args.duration < 0.25:
        parser.error("--duration must be at least 0.25 seconds and finite")
    try:
        route_path = Path(args.route).expanduser()
        spec = json.loads(route_path.read_text()) if route_path.is_file() else {}
        route = spec["waypoints"] if spec else args.route
        seed = args.seed if args.seed is not None else spec.get("seed", 17)
        env = make_measured_environment(route, seed)
        policy_file = args.checkpoint
        if policy_file is None and "ppo_checkpoint" in spec:
            policy_file = route_path.parent / spec["ppo_checkpoint"]
        controller = make_controller(args.method, policy_file)
    except (KeyError, ValueError) as error:
        parser.error(str(error))
    points = env.routes[0, : env.route_lengths[0]]
    x, y = points[0]
    yaw = spec.get("launch_yaw_rad", float(env.pose[0, 2]))
    spawn = np.array([x, y, yaw, 0, 0, 0], dtype=float)
    set_measurement(env, spawn)
    env.pose[0] = spawn
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    guest = args.runtime_package
    mapped_output = args.runtime_output or output
    prepare_world(
        args.condition,
        output,
        mapped_output,
        spawn,
        args.duration,
        args.mesh.resolve() if args.mesh else None,
    )
    partition = "BLUEBOAT_" + uuid.uuid4().hex
    prefix = shlex.split(os.environ.get("BLUEBOAT_RUNTIME_COMMAND", ""))
    plugin_dirs = [str(guest / "build"), str(guest / "build" / "vrx")]
    native = [
        *prefix,
        "env",
        "GZ_PARTITION=" + partition,
        "GZ_SIM_SYSTEM_PLUGIN_PATH=" + os.pathsep.join(plugin_dirs),
        "GZ_SIM_RESOURCE_PATH=" + str(guest / "models"),
        "OMP_NUM_THREADS=1",
        "LP_NUM_THREADS=1",
    ]
    process_env = dict(
        os.environ, BLUEBOAT_RUN_DIR=str(output), BLUEBOAT_PARTITION=partition
    )
    max_ticks = math.floor(args.duration * 4)
    actions = []
    terminal = "duration_limit"
    previous = np.zeros((1, 2), dtype=np.float32)
    state = spawn
    with ExitStack() as stack:

        def start(command, log_name, **kwargs):
            log = stack.enter_context((output / log_name).open("w"))
            proc = subprocess.Popen(
                [*native, *command],
                cwd=output,
                env=process_env,
                stderr=log,
                start_new_session=True,
                **kwargs,
            )
            stack.callback(stop, proc)
            return proc

        simulator_log = stack.enter_context((output / "gazebo.log").open("w"))
        simulator = subprocess.Popen(
            [
                *native,
                "gz",
                "sim",
                "-s",
                "--headless-rendering",
                "-v",
                "3",
                str(mapped_output / "world.sdf"),
            ],
            cwd=output,
            env=process_env,
            stdout=simulator_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        stack.callback(stop, simulator, signal.SIGINT)
        client = start(
            [args.runtime_python, "-u", str(guest / "native_step.py")],
            "transport.log",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        reply(client, "READY", 90)
        states = stack.enter_context((output / "state.csv").open())
        log = stack.enter_context((output / "commands.csv").open("w", newline=""))
        writer = csv.writer(log)
        writer.writerow(
            (
                "time_s",
                "x_m",
                "y_m",
                "yaw_rad",
                "surge_m_s",
                "sway_m_s",
                "yaw_rate_rad_s",
                "port_n",
                "starboard_n",
                "next_waypoint",
                "completed",
                "timed_out",
            )
        )
        for tick in range(max_ticks + 1):
            if tick:
                set_measurement(env, state)
                env.step(previous)
            complete, timeout = bool(env.completed[0]), bool(env.timed_out[0])
            at_end = complete or timeout or tick == max_ticks
            action = (
                np.zeros((1, 2), dtype=np.float32)
                if at_end
                else np.asarray(controller(env), dtype=np.float32)
            )
            if (
                action.shape != (1, 2)
                or not np.isfinite(action).all()
                or (abs(action) > 1.000001).any()
            ):
                raise ValueError(
                    "Policy must return two finite normalized thrust commands"
                )
            previous = np.clip(action, -1, 1)
            port, starboard = previous[0].astype(np.float64) * env.thrust_limit_n
            writer.writerow(
                [
                    tick / 4,
                    *state,
                    port,
                    starboard,
                    env.next_waypoint[0],
                    complete,
                    timeout,
                ]
            )
            if at_end:
                terminal = (
                    "completed"
                    if complete
                    else "timed_out"
                    if timeout
                    else "duration_limit"
                )
                break
            actions.append((port, starboard))
            for offset, steps in ((0, 10), (10, 10), (20, 5)):
                step_index = tick * 25 + offset
                client.stdin.write(
                    json.dumps([step_index / 100, port, starboard, steps]) + "\n"
                )
                client.stdin.flush()
                reply(client, "ACK", 15)
                row = state_at(states, (step_index + steps) / 100, simulator)
            state = np.array([row[1], row[2], row[6], row[7], row[8], row[12]])
    verify_thrust(output, actions, len(actions) * 25)
    result = {
        "controller": args.method,
        "condition": args.condition,
        "seed": seed,
        "waypoints": points.tolist(),
        "initial_state": spawn.tolist(),
        "terminal": terminal,
        "time_s": len(actions) / 4,
        "physics_steps": len(actions) * 25,
    }
    (output / "run.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
