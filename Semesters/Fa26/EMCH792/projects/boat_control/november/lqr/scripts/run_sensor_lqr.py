#!/usr/bin/env python3
"""Run a stepped GPS/IMU BlueBoat LQR trial. Author J.C. Vaught."""

import argparse
import csv
import json
import math
import multiprocessing
import os
import re
import signal
import subprocess
import sys
from collections import deque
from pathlib import Path
from threading import Condition
from xml.etree import ElementTree as ET

from run_experiment import (
    BASE_WORLD,
    ROOT,
    RUNS,
    create_world,
    file_digest,
    gazebo_command,
    gazebo_environment,
    next_run,
    provenance,
    require_element,
    write_json,
)

PHYSICS_DT = 0.01
CONTROL_DT = 0.05
STEPS_PER_COMMAND = 5
WORLD = "blueboat_sensor_lqr"
THRUST_SERVICE = "/blueboat_a/lqr/thrust"
IMU_TOPIC = "/blueboat_a/sensors/imu"
GPS_TOPIC = "/blueboat_a/sensors/gps"
STATE_COLUMNS = ("e_y_m", "e_psi_rad", "delta_u_m_s", "v_m_s", "r_rad_s")


def trial_world(settings, output):
    duration = settings["duration_s"]
    create_world(
        {
            **settings,
            "thrust": {
                "start_s": 0,
                "stop_s": duration,
                "port_n": 0,
                "starboard_n": 0,
            },
        },
        output,
    )
    tree = ET.parse(output / "world.sdf")
    world = require_element(tree.getroot(), "world")
    world.set("name", WORLD)
    # Pace the paused server to avoid flooding the transport with clock packets.
    require_element(world, "physics/real_time_factor").text = "1"
    original = require_element(ET.parse(BASE_WORLD).getroot(), "world")
    for system in ("Imu", "NavSat"):
        world.append(
            require_element(original, f"plugin[@name='gz::sim::systems::{system}']")
        )
    base_link = "model[@name='blueboat_a']/link[@name='base_link']"
    for sensor in ("navigation_imu", "navigation_gps"):
        require_element(world, base_link).append(
            require_element(original, f"{base_link}/sensor[@name='{sensor}']")
        )
    boat = require_element(world, "model[@name='blueboat_a']")
    thrust = require_element(boat, "plugin[@name='blueboat::OpenLoopThrust']")
    ET.SubElement(thrust, "step_start_schedule").text = "true"
    ET.SubElement(thrust, "thrust_service").text = THRUST_SERVICE
    ET.indent(tree, space="  ")
    tree.write(output / "world.sdf", encoding="utf-8", xml_declaration=True)


def sensor_time(message):
    stamp = message.header.stamp
    return stamp.sec * 1_000_000_000 + stamp.nsec


class SensorPackets:
    def __init__(self):
        self.condition = Condition()
        self.packets = deque()
        self.latest_gyro_ns = -1
        self.latest_gps_ns = -1

    def receive_gyro(self, message):
        stamp = sensor_time(message)
        with self.condition:
            self.packets.append((stamp, "gyro", (message.angular_velocity.z,)))
            self.latest_gyro_ns = max(stamp, self.latest_gyro_ns)
            self.condition.notify()

    def receive_gps(self, message):
        stamp = sensor_time(message)
        measurement = (
            message.latitude_deg,
            message.longitude_deg,
            message.velocity_east,
            message.velocity_north,
        )
        with self.condition:
            self.packets.append((stamp, "gps", measurement))
            self.latest_gps_ns = max(stamp, self.latest_gps_ns)
            self.condition.notify()

    def drain(self, tick):
        # All IMU samples should have arrived by the final physics step. At
        # every second controller tick the 10 Hz GPS also produces a fix.
        expected_imu = tick * 50_000_000
        expected_gps = expected_imu // 100_000_000 * 100_000_000
        with self.condition:
            complete = self.condition.wait_for(
                lambda: (
                    self.latest_gyro_ns >= expected_imu
                    and (expected_gps == 0 or self.latest_gps_ns >= expected_gps)
                ),
                timeout=0.3 if tick <= 2 else 5,
            )
            if not complete and tick > 2:
                raise RuntimeError(
                    f"Sensor timeout at {tick * CONTROL_DT:.2f} s "
                    f"(gyro {self.latest_gyro_ns / 1e9:.3f} s, "
                    f"GPS {self.latest_gps_ns / 1e9:.3f} s)"
                )
            packets = sorted(self.packets)
            self.packets.clear()
            return packets


def serve_steps(requests):
    # Native synchronous requests can block Python subscriber callbacks in the
    # same process. Keep service acknowledgments on a separate transport node.
    from gz.msgs10.boolean_pb2 import Boolean
    from gz.msgs10.vector3d_pb2 import Vector3d
    from gz.msgs10.world_control_pb2 import WorldControl
    from gz.transport13 import Node

    node = Node()
    while (item := requests.recv()) is not None:
        now, port, starboard = item
        command = Vector3d(x=port, y=starboard, z=now)
        ok, response = node.request(
            THRUST_SERVICE, command, Vector3d, Boolean, 10000 if now == 0 else 1000
        )
        if not ok or not response.data:
            requests.send(f"Thrust command was not acknowledged at {now:.2f} s")
            break
        advance = WorldControl(pause=True, multi_step=STEPS_PER_COMMAND)
        # Never retry a step request. Its effect can precede the reply.
        ok, response = node.request(
            f"/world/{WORLD}/control", advance, WorldControl, Boolean, 1000
        )
        if ok and not response.data:
            requests.send(f"World rejected stepping at {now:.2f} s")
            break
        requests.send(None)


def run_bridge(output):
    # This process reads only the configured reference, GPS and gyro. The
    # Gazebo-side propeller plugin writes its independent evaluation trace.
    from blueboat_lqr import LineLQR
    from gz.msgs10.imu_pb2 import IMU
    from gz.msgs10.navsat_pb2 import NavSat
    from gz.transport13 import Node

    settings = json.loads((output / "settings.json").read_text())
    controller = LineLQR(**settings["navigation"])
    write_json(output / "lqr_design.json", controller.design.as_dict())
    samples = SensorPackets()
    node = Node()
    node.subscribe(IMU, IMU_TOPIC, samples.receive_gyro)
    node.subscribe(NavSat, GPS_TOPIC, samples.receive_gps)

    context = multiprocessing.get_context("spawn")
    local, remote = context.Pipe()
    worker = context.Process(target=serve_steps, args=(remote,), daemon=True)
    worker.start()
    remote.close()
    try:
        log_trial(output, settings, controller, samples, local)
    finally:
        if worker.is_alive():
            try:
                local.send(None)
            except BrokenPipeError:
                pass
        local.close()
        worker.join(timeout=2)
        if worker.is_alive():
            worker.terminate()
            worker.join()


def log_trial(output, settings, controller, samples, requests):
    with (
        (output / "sensor_trace.csv").open("w", newline="") as trace_file,
        (output / "imu.csv").open("w", newline="") as imu_file,
        (output / "gps.csv").open("w", newline="") as gps_file,
    ):
        trace, gyro_log, gps_log = map(csv.writer, (trace_file, imu_file, gps_file))
        trace.writerow(
            (
                "time_s",
                "ready",
                "reason",
                *STATE_COLUMNS,
                "port_n",
                "starboard_n",
                "saturated",
            )
        )
        gyro_log.writerow(("time_s", "yaw_rate_rad_s"))
        gps_log.writerow(
            (
                "time_s",
                "latitude_deg",
                "longitude_deg",
                "velocity_east_m_s",
                "velocity_north_m_s",
            )
        )
        ticks = round(settings["duration_s"] / CONTROL_DT)
        for tick in range(ticks + 1):
            if tick:
                for stamp, kind, fields in samples.drain(tick):
                    row = (stamp / 1e9, *fields)
                    if kind == "gyro":
                        gyro_log.writerow(row)
                        controller.update_gyro(row[0], fields[0])
                    else:
                        gps_log.writerow(row)
                        controller.update_gps(row[0], *fields)
            now = tick * CONTROL_DT
            result = controller.step(now)
            trace.writerow(
                (
                    f"{now:.2f}",
                    int(result.ready),
                    result.reason,
                    *(result.state if result.ready else ("",) * len(STATE_COLUMNS)),
                    result.port_n,
                    result.starboard_n,
                    int(result.saturated),
                )
            )
            if tick == ticks:
                break
            requests.send((now, result.port_n, result.starboard_n))
            if error := requests.recv():
                raise RuntimeError(error)


def stop_server(server):
    if server.poll() is None:
        os.killpg(server.pid, signal.SIGINT)
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(server.pid, signal.SIGKILL)
        server.wait()


def run_trial(config, runs_root):
    settings = json.loads(config.read_text())
    if not re.fullmatch(r"sensor_lqr_[a-z0-9_]+", settings["experiment"]):
        raise ValueError("Invalid sensor LQR experiment name")
    if settings["step_size_s"] != PHYSICS_DT:
        raise ValueError("This bridge requires a 0.01 s physics step")
    duration = settings["duration_s"]
    if (
        not math.isfinite(duration)
        or duration <= 0
        or not math.isclose(duration / CONTROL_DT, round(duration / CONTROL_DT))
    ):
        raise ValueError("Duration must be a positive multiple of 0.05 s")
    output = next_run(runs_root.resolve() / settings["experiment"])
    print(f"Run directory: {output}", flush=True)
    write_json(output / "settings.json", settings)
    trial_world(settings, output)
    server_command = gazebo_command() + ["-s", "-v", "3", str(output / "world.sdf")]
    bridge_command = [
        os.environ.get("BLUEBOAT_PYTHON", sys.executable),
        str(Path(__file__).resolve()),
        "--bridge",
        str(output),
    ]
    provenance(config, settings, output, server_command)
    provenance_path = output / "provenance.json"
    record = json.loads(provenance_path.read_text())
    for filename in ("scripts/run_sensor_lqr.py", "scripts/blueboat_lqr.py"):
        record["input_sha256"][filename] = file_digest(ROOT / filename)
    record.update(
        sensors=[IMU_TOPIC, GPS_TOPIC],
        bridge_command=bridge_command,
        controller_period_s=CONTROL_DT,
        simulation_truth="Trace logged by the plant for evaluation only",
    )
    write_json(provenance_path, record)
    env = gazebo_environment(output, f"BLUEBOAT_LQR_{os.getpid()}")
    with (output / "gazebo.log").open("w") as gazebo_log:
        server = subprocess.Popen(
            server_command,
            cwd=ROOT,
            env=env,
            start_new_session=True,
            stdout=gazebo_log,
            stderr=subprocess.STDOUT,
        )
        try:
            subprocess.run(bridge_command, cwd=ROOT, env=env, check=True, timeout=180)
        finally:
            stop_server(server)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, nargs="?")
    parser.add_argument("--runs-root", type=Path, default=RUNS)
    parser.add_argument("--bridge", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.bridge is not None:
        run_bridge(args.bridge)
    elif args.config is not None:
        run_trial(args.config.resolve(), args.runs_root)
    else:
        parser.error("the trial configuration is required")


if __name__ == "__main__":
    main()
