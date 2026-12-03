"""Deterministic nonlinear MPC over bounded, feedback-generated thrust schedules."""

from __future__ import annotations

import math

import numpy as np
from numba import njit

CANDIDATES = [
    {
        "name": "guided_balanced",
        "horizon": 18,
        "active": 8.0,
        "geometry": 40.0,
        "progress": 2.0,
    },
    {
        "name": "guided_geometric",
        "horizon": 23,
        "active": 5.0,
        "geometry": 95.0,
        "progress": 1.6,
    },
    {
        "name": "guided_fast",
        "horizon": 18,
        "active": 3.0,
        "geometry": 35.0,
        "progress": 3.3,
    },
    {
        "name": "guided_active",
        "horizon": 18,
        "active": 22.0,
        "geometry": 40.0,
        "progress": 1.5,
    },
]
DEFAULT_CONFIG = CANDIDATES[0]

# Each row defines the longitudinal and lateral feedback used to generate
# one candidate thrust sequence. The first row is the established guidance.
SCHEDULES = np.asarray(
    [
        (0.73, 0.17, 0.19, 1.0, 0.0, 0.0),
        (0.78, 0.09, 0.30, 1.2, 0.0, 0.0),
        (0.78, 0.02, 0.27, 1.5, 0.0, 0.0),
        (0.78, 0.02, 0.30, 1.6, 0.13, 0.0),
        (0.78, 0.09, 0.33, 1.6, 0.25, 0.0),
        (0.78, 0.25, 0.31, 1.6, 0.13, 0.0),
        (0.80, 0.16, 0.40, 2.0, 0.30, 0.0),
        (0.75, 0.27, 0.45, 2.0, 0.45, 0.0),
        (0.70, 0.10, 0.17, 1.8, 0.18, 0.0),
        (0.62, 0.03, 0.13, 1.8, 0.20, 0.0),
        (0.74, 0.12, 0.26, 2.6, 0.05, 0.0),
        (0.75, 0.19, 0.25, 2.6, 0.12, 0.0),
        (0.80, 0.09, 0.34, 2.9, 0.23, 0.0),
        (0.74, 0.20, 0.27, 4.0, 0.00, 0.0),
        (0.76, 0.13, 0.25, 4.0, 0.17, 0.0),
        (0.76, 0.00, 0.14, 3.6, 0.27, 0.0),
        (0.88, 0.10, 0.48, 3.3, 0.20, 0.0),
        (0.89, 0.18, 0.40, 3.5, 0.29, 0.0),
        (0.89, 0.24, 0.38, 3.5, 0.36, 0.0),
        (0.85, 0.12, 0.21, 2.0, 0.23, 0.0),
        (0.76, 0.09, 0.22, 2.1, 0.24, 0.16),
        (0.78, 0.10, 0.29, 2.4, 0.30, 0.12),
        (0.77, 0.19, 0.32, 2.7, 0.36, 0.09),
        (0.78, 0.04, 0.27, 2.3, 0.28, 0.10),
        (0.83, 0.14, 0.39, 3.1, 0.34, 0.10),
        (0.85, 0.06, 0.40, 3.5, 0.29, 0.07),
        (0.78, 0.17, 0.25, 3.4, 0.32, 0.17),
        (0.81, 0.25, 0.36, 2.1, 0.44, 0.09),
    ],
    dtype=np.float64,
)


@njit(inline="always")
def _clamp(value, lo, hi):
    return min(hi, max(lo, value))


@njit(inline="always")
def _segment(px, py, x0, y0, x1, y1):
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    tx, ty = dx / length, dy / length
    along = (px - x0) * tx + (py - y0) * ty
    cross = tx * (py - y0) - ty * (px - x0)
    excess = along - _clamp(along, 0.0, length)
    return tx, ty, length, along, cross, cross * cross + excess * excess


@njit(inline="always")
def _guidance(state, route, index, last, schedule, thrust_limit):
    x, y, yaw, surge, sway, yaw_rate = state
    x0, y0 = route[index - 1]
    x1, y1 = route[index]
    tx, ty, length, along, cross, _ = _segment(x, y, x0, y0, x1, y1)
    cruise, turn_floor, brake, heading_strength, turn_lead, vertex_grace = schedule
    lookahead = _clamp((0.55 + 0.75 * max(surge, 0.0)) / heading_strength, 0.23, 1.35)
    aim = _clamp(along + lookahead, 0.0, length)
    aim_x, aim_y = x0 + aim * tx, y0 + aim * ty
    turn = 0.0
    if index < last:
        dx = route[index + 1, 0] - x1
        dy = route[index + 1, 1] - y1
        turn = math.atan2(tx * dy - ty * dx, tx * dx + ty * dy)
    turn_severity = min(abs(turn) / (0.5 * math.pi), 1.0)
    gate_remaining = max(0.0, length - along)
    distance = math.hypot(x1 - x, y1 - y)
    heading = math.atan2(aim_y - y, aim_x - x)
    heading += turn * max(0.0, 1.0 - gate_remaining / 0.70) * turn_lead
    if vertex_grace > 0.0 and index > 1:
        prev_x, prev_y = route[index - 2]
        ptx, pty, plen, palong, pcross, _ = _segment(x, y, prev_x, prev_y, x0, y0)
        before_vertex = plen - palong
        bend = math.atan2(ptx * ty - pty * tx, ptx * tx + pty * ty)
        if (
            vertex_grace < before_vertex < 0.42
            and abs(pcross) < 0.18
            and abs(bend) > 0.34
        ):
            # The ordered gate begins a fraction of a metre before the corner.
            # One plan family continues the incoming leg toward the vertex.
            strength = max(0.0, 1.0 - before_vertex / 0.36)
            heading = math.atan2(y0 - y, x0 - x) + bend * strength * turn_lead
            gate_remaining, distance, cross = (
                before_vertex,
                math.hypot(x0 - x, y0 - y),
                pcross,
            )
            turn_severity = min(abs(bend) / (0.5 * math.pi), 1.0)
    slip = math.atan2(sway, max(0.26, surge))
    heading_error = (heading - yaw - 0.75 * slip + math.pi) % (2.0 * math.pi) - math.pi

    corner_speed = 0.47 - (0.47 - turn_floor) * turn_severity
    if index == last and turn_severity == 0.0:
        corner_speed = 0.55
    approach = max(gate_remaining, distance - 0.1)
    target_speed = min(
        cruise, math.sqrt(corner_speed * corner_speed + 2.0 * brake * approach)
    )
    target_speed *= max(0.0, math.cos(heading_error)) ** 1.5
    target_speed /= 1.0 + 0.45 * abs(cross) + 0.6 * abs(yaw_rate)
    yaw_target = _clamp(
        (1.55 + 0.50 * (heading_strength - 1.0)) * heading_error, -0.85, 0.85
    )
    acceleration = _clamp(1.70 * (target_speed - surge), -0.63, 0.52)
    angular_acceleration = 2.25 * (yaw_target - yaw_rate)
    force = (
        43.0 * acceleration
        - 59.0 * sway * yaw_rate
        + 8.0 * surge
        + 22.0 * abs(surge) * surge
    )
    moment = (
        17.5 * angular_acceleration
        + 16.0 * surge * sway
        + 4.0 * yaw_rate
        + 4.0 * abs(yaw_rate) * yaw_rate
    )
    max_force = 2.0 * thrust_limit
    differential = _clamp(moment / 0.30, -max_force, max_force)
    capacity = max_force - abs(differential)
    force = _clamp(force, -capacity, capacity)
    return (force - differential) / max_force, (force + differential) / max_force


@njit(inline="always")
def _predict(state, port, starboard, thrust_limit, dt, substeps):
    x, y, yaw, surge, sway, rate = state
    force = thrust_limit * (port + starboard)
    moment = 0.30 * thrust_limit * (starboard - port)
    for _ in range(substeps):
        du = (
            force + 59.0 * sway * rate - 8.0 * surge - 22.0 * abs(surge) * surge
        ) / 43.0
        dv = (-43.0 * surge * rate - 20.0 * sway - 35.0 * abs(sway) * sway) / 59.0
        dr = (moment - 16.0 * surge * sway - 4.0 * rate - 4.0 * abs(rate) * rate) / 17.5
        surge += du * dt
        sway += dv * dt
        rate += dr * dt
        yaw += rate * dt
        x += (surge * math.cos(yaw) - sway * math.sin(yaw)) * dt
        y += (surge * math.sin(yaw) + sway * math.cos(yaw)) * dt
    return x, y, yaw, surge, sway, rate


@njit(inline="always")
def _passed(x0, y0, x1, y1, target_x, target_y, tx, ty, radius_sq):
    dx, dy = x1 - x0, y1 - y0
    denominator = dx * dx + dy * dy
    if denominator < 1e-12 or dx * tx + dy * ty <= 0:
        return False
    alpha = _clamp(
        ((target_x - x0) * dx + (target_y - y0) * dy) / denominator, 0.0, 1.0
    )
    miss_x = x0 + alpha * dx - target_x
    miss_y = y0 + alpha * dy - target_y
    return miss_x * miss_x + miss_y * miss_y <= radius_sq


@njit
def _solve(
    poses,
    routes,
    indices,
    lengths,
    inactive,
    schedules,
    dt,
    thrust,
    gate_radius,
    horizon,
    active_w,
    geometry_w,
    progress_w,
    refine,
):
    offsets = np.array(
        (
            (0.16, 0.0),
            (-0.16, 0.0),
            (0.0, 0.20),
            (0.0, -0.20),
            (0.18, 0.20),
            (0.18, -0.20),
            (-0.18, 0.20),
            (-0.18, -0.20),
        )
    )
    output = np.zeros((len(poses), 2), dtype=np.float64)
    radius_sq = gate_radius * gate_radius
    substeps = max(1, round(dt / 0.04))
    integration_dt = dt / substeps
    for lane in range(len(poses)):
        if inactive[lane]:
            continue
        start_index = int(indices[lane])
        last = min(int(lengths[lane]) - 1, start_index + 2)
        route = routes[lane]
        initial = (
            poses[lane, 0],
            poses[lane, 1],
            poses[lane, 2],
            poses[lane, 3],
            poses[lane, 4],
            poses[lane, 5],
        )
        best_cost = math.inf
        best_schedule = 0
        n_profiles = len(schedules)
        n_refinements = len(offsets) if refine else 0
        for attempt in range(n_profiles + n_refinements):
            base = attempt if attempt < n_profiles else best_schedule
            schedule = schedules[base]
            state = initial
            index = start_index
            arc_offset = 0.0
            cost = 0.0
            first_port, first_starboard = 0.0, 0.0
            prior_sq, active_sq, progress = 0.0, 0.0, 0.0
            for step in range(horizon):
                port, starboard = _guidance(state, route, index, last, schedule, thrust)
                if attempt >= n_profiles and step < 2:
                    common, differential = offsets[attempt - n_profiles]
                    port = _clamp(port + common - differential, -1.0, 1.0)
                    starboard = _clamp(starboard + common + differential, -1.0, 1.0)
                if step == 0:
                    first_port, first_starboard = port, starboard
                old_x, old_y = state[0], state[1]
                state = _predict(
                    state, port, starboard, thrust, integration_dt, substeps
                )
                x, y = state[0], state[1]
                ax, ay = route[index - 1]
                bx, by = route[index]
                tx, ty, seg_length, along, _, active_sq = _segment(x, y, ax, ay, bx, by)
                passed = _passed(old_x, old_y, x, y, bx, by, tx, ty, radius_sq)
                terminal = passed and index == last
                if passed and index < last:
                    arc_offset += seg_length
                    prior_sq = active_sq
                    index += 1
                    ax, ay = bx, by
                    bx, by = route[index]
                    _, _, seg_length, along, _, active_sq = _segment(
                        x, y, ax, ay, bx, by
                    )
                else:
                    prior_sq = active_sq
                    if index > 1:
                        px, py = route[index - 2]
                        _, _, _, _, _, prior_sq = _segment(x, y, px, py, ax, ay)
                near_sq = min(active_sq, prior_sq)
                progress = arc_offset + _clamp(along, 0.0, seg_length)
                cost += dt * (
                    active_w * min(4.0, active_sq)
                    + geometry_w * min(4.0, near_sq)
                    + 0.012 * (port * port + starboard * starboard)
                )
                if terminal:
                    progress = arc_offset + seg_length
                    break
            cost += dt * (
                active_w * min(4.0, active_sq) + geometry_w * min(4.0, near_sq)
            )
            cost -= progress_w * progress
            if cost < best_cost:
                best_cost = cost
                if attempt < n_profiles:
                    best_schedule = attempt
                output[lane, 0] = first_port
                output[lane, 1] = first_starboard
    return output


class GuidedMPC:
    """Replan over a small feedback-generated action family each control tick."""

    def __init__(self, config: dict | None):
        self.config = {**DEFAULT_CONFIG, **(config or {})}

    def __call__(self, env) -> np.ndarray:
        c = self.config
        return _solve(
            env.pose,
            env.routes,
            env.next_waypoint,
            env.route_lengths,
            env.completed | env.timed_out,
            SCHEDULES,
            float(env.dt),
            float(env.thrust_limit_n),
            float(env.gate_radius_m),
            int(c["horizon"]),
            float(c["active"]),
            float(c["geometry"]),
            float(c["progress"]),
            bool(c.get("refine", True)),
        )


def make_controller(config: dict | None = None) -> GuidedMPC:
    return GuidedMPC(config)
