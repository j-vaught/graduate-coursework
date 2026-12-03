"""Cascaded PID route-following baselines for the calm planar boat model.

The outer course PID uses heading error and measured yaw rate (derivative on
measurement). The inner loops regulate yaw rate and surge speed using the
plant's assumed damping terms, with actuator saturation and integral clamping.
"""

from __future__ import annotations

import numpy as np

CANDIDATES = [
    {
        "name": "pid_precise",
        "lookahead_m": 0.38,
        "cruise_m_s": 0.52,
        "turn_floor_m_s": 0.10,
        "brake_m_s2": 0.28,
        "heading_kp": 2.6,
        "heading_ki": 0.01,
        "heading_kd": 1.25,
        "rate_kp": 2.0,
        "rate_ki": 0.012,
        "speed_kp": 1.9,
        "speed_ki": 0.08,
    },
    {
        "name": "pid_balanced",
        "lookahead_m": 0.60,
        "cruise_m_s": 0.68,
        "turn_floor_m_s": 0.18,
        "brake_m_s2": 0.28,
        "heading_kp": 2.5,
        "heading_ki": 0.012,
        "heading_kd": 1.10,
        "rate_kp": 1.9,
        "rate_ki": 0.012,
        "speed_kp": 2.0,
        "speed_ki": 0.08,
    },
    {
        "name": "pid_fast",
        "lookahead_m": 1.15,
        "cruise_m_s": 0.88,
        "turn_floor_m_s": 0.22,
        "brake_m_s2": 0.34,
        "heading_kp": 2.6,
        "heading_ki": 0.01,
        "heading_kd": 1.20,
        "rate_kp": 2.0,
        "rate_ki": 0.01,
        "speed_kp": 2.1,
        "speed_ki": 0.10,
    },
    {
        "name": "pid_cautious",
        "lookahead_m": 0.32,
        "cruise_m_s": 0.48,
        "turn_floor_m_s": 0.08,
        "brake_m_s2": 0.24,
        "heading_kp": 3.0,
        "heading_ki": 0.008,
        "heading_kd": 1.45,
        "rate_kp": 2.2,
        "rate_ki": 0.01,
        "speed_kp": 1.8,
        "speed_ki": 0.07,
    },
]
DEFAULT_CONFIG = CANDIDATES[1]


class PIDController:
    """Batched route PID with turn preview, sideslip correction and antiwindup."""

    def __init__(self, n: int, dt: float, config: dict):
        self.n = n
        self.dt = dt
        self.c = {**config}
        self.heading_i = np.zeros(n)
        self.rate_i = np.zeros(n)
        self.speed_i = np.zeros(n)

    @staticmethod
    def wrap(angle: np.ndarray) -> np.ndarray:
        return (angle + np.pi) % (2 * np.pi) - np.pi

    def __call__(self, env) -> np.ndarray:
        c = self.c
        rows = np.arange(self.n)
        pose = env.pose
        position = pose[:, :2]
        yaw, surge, sway, yaw_rate = pose[:, 2:].T
        idx = env.next_waypoint
        last = env.route_lengths - 1

        start = env.routes[rows, idx - 1]
        target = env.routes[rows, idx]
        leg = target - start
        length = np.maximum(np.linalg.norm(leg, axis=1), 1e-9)
        tangent = leg / length[:, None]
        rel = position - start
        along = np.sum(rel * tangent, axis=1)
        cross = tangent[:, 0] * rel[:, 1] - tangent[:, 1] * rel[:, 0]

        # Preview a point on the known polyline by arc length. This starts the
        # turn before the ordered gate, while the short lookahead preserves
        # corner accuracy at low speed.
        lookahead = np.clip(c["lookahead_m"] + 0.55 * np.maximum(surge, 0.0), 0.30, 1.8)
        projection = start + np.clip(along, 0.0, length)[:, None] * tangent
        preview = target.copy()
        distance_to_vertex = np.maximum(0.0, length - along)
        found = lookahead <= distance_to_vertex
        preview[found] = projection[found] + lookahead[found, None] * tangent[found]
        distance_ahead = np.maximum(0.0, lookahead - distance_to_vertex)
        for offset in range(env.max_waypoints):
            segment_start_index = np.minimum(idx + offset, last)
            segment_end_index = np.minimum(segment_start_index + 1, last)
            segment_start = env.routes[rows, segment_start_index]
            segment_end = env.routes[rows, segment_end_index]
            segment = segment_end - segment_start
            segment_length = np.linalg.norm(segment, axis=1)
            choose = (~found) & (distance_ahead <= segment_length)
            fraction = np.divide(
                distance_ahead,
                np.maximum(segment_length, 1e-9),
                out=np.zeros_like(distance_ahead),
                where=segment_length > 1e-9,
            )
            preview[choose] = (
                segment_start[choose] + fraction[choose, None] * segment[choose]
            )
            found |= choose
            distance_ahead = np.where(
                found, distance_ahead, distance_ahead - segment_length
            )
        preview[~found] = env.routes[rows[~found], last[~found]]

        preview_vector = preview - position
        preview_bearing = np.arctan2(preview_vector[:, 1], preview_vector[:, 0])
        # LOS correction to the active segment is blended in so the controller
        # does not cut the bend into an open loop chord.
        path_bearing = np.arctan2(tangent[:, 1], tangent[:, 0])
        cross_track_bearing = path_bearing - np.arctan2(
            cross, np.maximum(0.45, lookahead)
        )
        preview_weight = np.clip(lookahead / (lookahead + 0.55), 0.0, 0.70)
        course_reference = cross_track_bearing + preview_weight * self.wrap(
            preview_bearing - cross_track_bearing
        )
        sideslip = np.arctan2(sway, np.maximum(0.22, np.abs(surge)))
        heading_reference = course_reference - 0.70 * sideslip
        heading_error = self.wrap(heading_reference - yaw)

        # Find the next corner on the active route leg and brake to a speed
        # selected from its turn angle and remaining stopping distance.
        following = env.routes[rows, np.minimum(idx + 1, last)]
        next_leg = following - target
        turn_angle = np.abs(
            np.arctan2(
                tangent[:, 0] * next_leg[:, 1] - tangent[:, 1] * next_leg[:, 0],
                np.sum(tangent * next_leg, axis=1),
            )
        )
        has_turn = idx < last
        turn_angle = np.where(has_turn, turn_angle, 0.0)
        corner_speed = c["cruise_m_s"] - 0.43 * np.clip(
            turn_angle / (0.5 * np.pi), 0.0, 1.0
        )
        corner_speed = np.maximum(c["turn_floor_m_s"], corner_speed)
        distance_to_corner = np.maximum(0.0, length - along)
        target_speed = np.sqrt(
            corner_speed**2 + 2.0 * c["brake_m_s2"] * distance_to_corner
        )
        target_speed = np.minimum(target_speed, c["cruise_m_s"])
        target_speed *= np.clip(np.cos(heading_error), 0.0, 1.0) ** 1.2
        target_speed /= 1.0 + 0.25 * np.abs(cross)

        # PID course output includes derivative on measured yaw rate. Integral
        # terms are bounded and rejected when the steering actuator saturates.
        old_heading_i = self.heading_i.copy()
        self.heading_i = np.clip(self.heading_i + heading_error * self.dt, -1.5, 1.5)
        desired_yaw_rate = (
            c["heading_kp"] * heading_error
            + c["heading_ki"] * self.heading_i
            - c["heading_kd"] * yaw_rate
        )
        desired_yaw_rate = np.clip(desired_yaw_rate, -0.90, 0.90)
        rate_error = desired_yaw_rate - yaw_rate
        old_rate_i = self.rate_i.copy()
        self.rate_i = np.clip(self.rate_i + rate_error * self.dt, -2.0, 2.0)
        angular_acceleration = c["rate_kp"] * rate_error + c["rate_ki"] * self.rate_i
        moment = (
            17.5 * angular_acceleration
            + 16.0 * surge * sway
            + 4.0 * yaw_rate
            + 4.0 * np.abs(yaw_rate) * yaw_rate
        )
        max_force = 2.0 * env.thrust_limit_n
        raw_differential = moment / 0.30
        differential = np.clip(raw_differential, -max_force, max_force)
        steer_saturated = np.abs(raw_differential) > max_force
        self.rate_i = np.where(steer_saturated, old_rate_i, self.rate_i)
        capacity = max_force - np.abs(differential)

        speed_error = target_speed - surge
        old_speed_i = self.speed_i.copy()
        self.speed_i = np.clip(self.speed_i + speed_error * self.dt, -3.0, 3.0)
        acceleration = np.clip(
            c["speed_kp"] * speed_error + c["speed_ki"] * self.speed_i,
            -0.65,
            0.55,
        )
        drag = 8.0 * surge + 22.0 * np.abs(surge) * surge
        force = 43.0 * acceleration - 59.0 * sway * yaw_rate + drag
        force = np.clip(force, -capacity, capacity)
        speed_saturated = np.abs(force) >= capacity - 1e-8
        self.speed_i = np.where(speed_saturated, old_speed_i, self.speed_i)
        self.heading_i = np.where(steer_saturated, old_heading_i, self.heading_i)

        command = (
            np.column_stack((force - differential, force + differential)) / max_force
        )
        command[env.completed | env.timed_out] = 0.0
        return np.clip(command, -1.0, 1.0)


def make_controller(config: dict | None = None):
    """Return a fresh stateful batched controller for each evaluator rollout."""
    selected = DEFAULT_CONFIG if config is None else config
    state = {}

    def controller(env) -> np.ndarray:
        if not state:
            state["pid"] = PIDController(env.n, env.dt, selected)
        return state["pid"](env)

    return controller
