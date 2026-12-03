"""Send one thrust command and one bounded step to a paused Gazebo world."""

import json
import sys
import time

from gz.msgs10.boolean_pb2 import Boolean
from gz.msgs10.vector3d_pb2 import Vector3d
from gz.msgs10.world_control_pb2 import WorldControl
from gz.transport13 import Node


def main():
    node = Node()
    world = "/world/blueboat_sensor_lqr/control"
    thrust = "/blueboat_a/lqr/thrust"
    deadline = time.monotonic() + 90
    while not {world, thrust}.issubset(set(node.service_list())):
        if time.monotonic() > deadline:
            raise RuntimeError("Gazebo world or thrust service failed discovery")
        time.sleep(0.1)
    print("READY", flush=True)
    for line in sys.stdin:
        stamp, port, starboard, steps = json.loads(line)
        command = Vector3d(x=port, y=starboard, z=stamp)
        ok, ack = node.request(thrust, command, Vector3d, Boolean, 7000)
        if not ok or not ack.data:
            raise RuntimeError(f"Thrust rejected at {stamp}")
        if steps:
            command = WorldControl(pause=True, multi_step=steps)
            ok, ack = node.request(world, command, WorldControl, Boolean, 7000)
            if not ok or not ack.data:
                raise RuntimeError(f"Step not acknowledged at {stamp}")
        print("ACK", flush=True)


if __name__ == "__main__":
    main()
