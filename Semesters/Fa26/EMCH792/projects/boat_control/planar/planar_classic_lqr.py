"""Model-derived discrete LQR baseline for the calm planar route simulator.

This controller uses only current navigation state and the next three route
vertices available to the learned actor. It combines a discrete LQR lateral
and yaw loop with a bounded surge speed loop and geometric corner braking.
"""

from __future__ import annotations

import math
from typing import TypedDict

import numpy as np

from .planar_route_hydro import PlanarRouteBatch


class LQRConfig(TypedDict):
    name: str
    cruise_m_s: float
    corner_floor_m_s: float
    corner_gain: float
    lookahead_m: float
    q_diag: list[float]
    r_scale: float


CANDIDATES: list[LQRConfig] = [
    {
        "name": "lqr_fast",
        "cruise_m_s": 0.80,
        "corner_floor_m_s": 0.20,
        "corner_gain": 0.84,
        "lookahead_m": 1.0,
        "q_diag": [32.0, 1.0, 0.5, 0.4],
        "r_scale": 1.0,
    },
    {
        "name": "lqr_balanced",
        "cruise_m_s": 0.70,
        "corner_floor_m_s": 0.15,
        "corner_gain": 0.85,
        "lookahead_m": 1.0,
        "q_diag": [48.0, 0.6, 0.5, 0.4],
        "r_scale": 1.0,
    },
    {
        "name": "lqr_precise",
        "cruise_m_s": 0.58,
        "corner_floor_m_s": 0.12,
        "corner_gain": 0.88,
        "lookahead_m": 1.0,
        "q_diag": [64.0, 0.5, 0.5, 0.4],
        "r_scale": 1.0,
    },
]
DEFAULT_CONFIG: LQRConfig = CANDIDATES[2]


class DiscreteLQR:
    def __init__(self, config: LQRConfig | None = None):
        self.config: LQRConfig = (DEFAULT_CONFIG if config is None else config).copy()
        self.config.setdefault("name", "lqr_custom")
        self._gain = self._design_gain()

    def _design_gain(self) -> np.ndarray:
        # Linearized 3-DOF sway/yaw dynamics at the nominal cruise speed.
        dt = 0.25
        speed = float(self.config["cruise_m_s"])
        mu, mv, mr = 43.0, 59.0, 17.5
        dv, dr = 20.0, 4.0
        continuous = np.array(
            [
                [0.0, speed, 1.0, 0.0],
                [0.0, 0.0, 0.0, 1.0],
                [0.0, 0.0, -dv / mv, -speed * mu / mv],
                [0.0, 0.0, -(mv - mu) * speed / mr, -dr / mr],
            ],
            dtype=np.float64,
        )
        input_matrix = np.array([[0.0], [0.0], [0.0], [1.0 / mr]])
        a = np.eye(4)
        b = np.zeros((4, 1))
        integration_dt = 0.01
        for _ in range(round(dt / integration_dt)):
            substep_a = np.eye(4) + continuous * integration_dt
            substep_b = input_matrix * integration_dt
            b = substep_a @ b + substep_b
            a = substep_a @ a
        q = np.diag(self.config.get("q_diag", [5.0, 7.0, 0.4, 0.8]))
        r = np.array([[0.16 * float(self.config["r_scale"])]])
        p = q.copy()
        for _ in range(2000):
            bt_p = b.T @ p
            gain = np.linalg.solve(r + bt_p @ b, bt_p @ a)
            p_next = q + a.T @ p @ a - a.T @ p @ b @ gain
            if np.max(np.abs(p_next - p)) < 1e-10:
                p = p_next
                break
            p = p_next
        return np.linalg.solve(r + b.T @ p @ b, b.T @ p @ a).reshape(4)

    @staticmethod
    def _wrap(angle: float) -> float:
        return (angle + np.pi) % (2.0 * np.pi) - np.pi

    def __call__(self, env: PlanarRouteBatch) -> np.ndarray:
        n = env.n
        action = np.zeros((n, 2), dtype=np.float32)
        idx, _, end, tangent, seg_len, along, cross = env._active_geometry()
        pose = env.pose
        yaw, surge, sway, yaw_rate = pose[:, 2:].T
        lateral_force = np.zeros(n)
        target_speed = np.full(n, float(self.config["cruise_m_s"]))
        lookahead = float(self.config["lookahead_m"])
        for i in range(n):
            k = int(idx[i])
            route = env.routes[i, : int(env.route_lengths[i])]
            # Start on the active segment, then follow the next three visible vertices.
            origin = pose[i, :2]
            remaining = lookahead
            active_remaining = max(0.0, float(seg_len[i] - along[i]))
            if remaining <= active_remaining:
                aim = end[i] - (active_remaining - remaining) * tangent[i]
            else:
                remaining -= active_remaining
                aim = end[i].copy()
                for j in range(k, min(k + 2, len(route) - 1)):
                    a, b = route[j], route[j + 1]
                    vec = b - a
                    length = float(np.linalg.norm(vec))
                    if remaining <= length:
                        aim = a + remaining * vec / max(length, 1e-12)
                        break
                    remaining -= length
                    aim = b
            desired_heading = math.atan2(aim[1] - origin[1], aim[0] - origin[0])
            heading_error = float(self._wrap(yaw[i] - desired_heading))
            # Signed cross-track error is relative to the active finite segment.
            # The LQR state convention uses e_y positive to port of the route.
            ey = float(cross[i])

            # Brake for each corner within the actor's three-point preview.
            distance_to_corner = max(0.0, float(seg_len[i] - along[i]))
            for waypoint in range(k, min(k + 2, len(route) - 1)):
                inbound = route[waypoint] - route[waypoint - 1]
                outbound = route[waypoint + 1] - route[waypoint]
                ni, no = np.linalg.norm(inbound), np.linalg.norm(outbound)
                if ni > 1e-8 and no > 1e-8:
                    turn = abs(
                        math.atan2(
                            inbound[0] * outbound[1] - inbound[1] * outbound[0],
                            np.dot(inbound, outbound),
                        )
                    )
                    severity = math.sin(min(turn, math.pi) / 2.0)
                    corner_speed = max(
                        float(self.config["corner_floor_m_s"]),
                        float(self.config["cruise_m_s"])
                        * (1.0 - float(self.config["corner_gain"]) * severity),
                    )
                    braking = math.sqrt(
                        corner_speed**2 + 2.0 * 0.42 * distance_to_corner
                    )
                    target_speed[i] = min(target_speed[i], braking)
                if waypoint + 1 < len(route) - 1:
                    distance_to_corner += float(
                        np.linalg.norm(route[waypoint + 1] - route[waypoint])
                    )

            state = np.array([ey, heading_error, sway[i], yaw_rate[i]])
            lateral_force[i] = -float(self._gain @ state)

        # Convert LQR yaw moment plus surge force into differential thruster commands.
        drag = 8.0 * surge + 22.0 * np.abs(surge) * surge
        total_force = np.clip(drag + 18.0 * (target_speed - surge), -18.0, 18.0)
        moment = np.clip(lateral_force, -6.0, 6.0)
        differential_force = moment / 0.30
        surge_capacity = 20.0 - np.abs(differential_force)
        total_force = np.clip(total_force, -surge_capacity, surge_capacity)
        port = 0.5 * (total_force - differential_force)
        starboard = 0.5 * (total_force + differential_force)
        action[:, 0] = port / 10.0
        action[:, 1] = starboard / 10.0
        inactive = env.completed | env.timed_out
        action[inactive] = 0.0
        return action


def make_controller(config: LQRConfig | None = None) -> DiscreteLQR:
    """Build a model-derived LQR controller for one environment batch."""
    return DiscreteLQR(config)
