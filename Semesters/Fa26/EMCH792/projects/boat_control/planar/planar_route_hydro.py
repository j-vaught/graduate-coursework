"""Vectorized calm-water 3-DOF planar boat environment for route tracking.

Model parameters are illustrative small-craft engineering assumptions, not
identified BlueBoat values. Coordinates are world-frame SI and body velocities
are surge, sway, yaw rate. Actions are normalized differential propeller thrust.
"""

from __future__ import annotations

import math

import numpy as np

ROUTE_FAMILIES = ("straight", "gentle", "hard", "multi", "survey")
THRUST_LIMIT_N = 10.0
THRUSTER_ARM_M = 0.30
DEFAULT_CONTROL_DT_S = 0.25
INTEGRATION_DT_S = 0.01
DEFAULT_GATE_RADIUS_M = 0.35
TIME_COST_PER_S = 0.001
FINISH_REWARD = 0.5
LOOKAHEAD_WAYPOINTS = 3
MAX_WAYPOINTS = 12


class PlanarRouteBatch:
    """Batched 3-DOF direct-thrust simulator with seeded randomized routes.

    Observation (20 values) contains three upcoming route points in body axes,
    active-leg signed lateral and along errors, next-turn angle/distance,
    surge/sway/yaw-rate, route progress and remaining distance. Each call
    advances 0.25 s with 0.01 s hydrodynamic substeps by default. Gates require
    forward passage within 0.35 m of each ordered vertex, including the finish.
    """

    observation_size = 16
    thrust_limit_n = THRUST_LIMIT_N

    def __init__(
        self,
        n_envs: int,
        seed: int = 0,
        dt: float = DEFAULT_CONTROL_DT_S,
        gate_radius_m: float = DEFAULT_GATE_RADIUS_M,
        max_waypoints: int = MAX_WAYPOINTS,
    ):
        if isinstance(n_envs, bool) or int(n_envs) != n_envs or n_envs < 1:
            raise ValueError("n_envs must be a positive integer")
        if not math.isfinite(dt) or not 0 < dt <= 1:
            raise ValueError("dt must be in (0, 1] seconds")
        if not math.isfinite(gate_radius_m) or gate_radius_m <= 0 or max_waypoints < 2:
            raise ValueError("invalid gate radius or max_waypoints")
        self.n, self.dt = int(n_envs), float(dt)
        self.gate_radius_m, self.max_waypoints = (
            float(gate_radius_m),
            int(max_waypoints),
        )
        self.integration_steps = max(1, round(dt / INTEGRATION_DT_S))
        self.substep = self.dt / self.integration_steps
        self.rng = np.random.default_rng(seed)
        self.m_u_kg, self.m_v_kg, self.m_r_kg_m2 = 43.0, 59.0, 17.5
        self.d_u_linear, self.d_u_quadratic = 8.0, 22.0
        self.d_v_linear, self.d_v_quadratic = 20.0, 35.0
        self.d_r_linear, self.d_r_quadratic = 4.0, 4.0
        self.pose = np.zeros((self.n, 6))
        self.routes = np.zeros((self.n, self.max_waypoints, 2))
        self.route_lengths = np.full(self.n, 2, dtype=np.int64)
        self.next_waypoint = np.ones(self.n, dtype=np.int64)
        self.thrust_n = np.zeros((self.n, 2))
        self.elapsed_s = np.zeros(self.n)
        self.episode_steps = np.zeros(self.n, dtype=np.int64)
        self.episode_generation = np.zeros(self.n, dtype=np.int64)
        self.completed = np.zeros(self.n, dtype=bool)
        self.timed_out = np.zeros(self.n, dtype=bool)
        self.corners_reached = np.zeros(self.n, dtype=np.int64)
        self.route_distance_m = np.ones(self.n)
        self.segment_lengths = np.zeros((self.n, self.max_waypoints - 1))
        self.cumulative_lengths = np.zeros((self.n, self.max_waypoints))
        self.cross_track_squared_sum = np.zeros(self.n)
        self.cross_track_samples = np.zeros(self.n, dtype=np.int64)
        self.max_time_s = np.full(self.n, 45.0)
        self.family = np.full(self.n, "straight", dtype=object)
        self.seed = np.zeros(self.n, dtype=np.int64)
        self.reset()

    def _make_route(self, rng: np.random.Generator, family: str) -> np.ndarray:
        if family not in ROUTE_FAMILIES:
            raise ValueError(f"family must be one of {ROUTE_FAMILIES}")
        choices = {
            "straight": (1, 1),
            "gentle": (2, 3),
            "hard": (2, 3),
            "multi": (4, 7),
            "survey": (6, 10),
        }
        count = min(
            int(rng.integers(choices[family][0], choices[family][1] + 1)),
            self.max_waypoints - 1,
        )
        heading = float(rng.uniform(-math.pi, math.pi))
        point = np.zeros(2)
        route = [point.copy()]
        turn_sign = int(rng.choice((-1, 1)))
        for index in range(count):
            if family == "straight" or (family == "multi" and index == 0):
                angle = 0.0
            elif family == "gentle":
                angle = turn_sign * math.radians(float(rng.uniform(20, 48)))
            elif family == "hard":
                angle = turn_sign * math.radians(float(rng.uniform(62, 108)))
            elif family == "survey":
                angle = turn_sign * math.radians(float(rng.uniform(38, 72)))
            else:
                angle = turn_sign * math.radians(
                    float(rng.choice((25, 40, 55, 72, 88, 105)))
                )
            heading += angle
            point = point + float(rng.uniform(5.0, 12.0)) * np.array(
                (math.cos(heading), math.sin(heading))
            )
            route.append(point.copy())
            if family in ("multi", "survey") or rng.random() < 0.22:
                turn_sign *= -1
        return np.asarray(route)

    def reset(self, indices=None, seeds=None, families=None, routes=None) -> np.ndarray:
        """Reset chosen lanes. Optional seeds and route family are one per lane."""
        rows = np.arange(self.n) if indices is None else np.asarray(indices, dtype=int)
        if (
            rows.ndim != 1
            or np.any(rows < 0)
            or np.any(rows >= self.n)
            or len(np.unique(rows)) != len(rows)
        ):
            raise ValueError("indices must be unique valid environment rows")
        if seeds is None:
            seed_values = self.rng.integers(0, 2**32, len(rows), dtype=np.uint64)
        else:
            seed_values = np.asarray(seeds, dtype=np.uint64)
            if seed_values.ndim == 0:
                seed_values = np.repeat(seed_values, len(rows))
            if seed_values.shape != (len(rows),):
                raise ValueError("seeds must provide one value per lane")
        if families is None:
            family_values = [
                ROUTE_FAMILIES[int(i)]
                for i in self.rng.integers(0, len(ROUTE_FAMILIES), len(rows))
            ]
        elif isinstance(families, str):
            family_values = [families] * len(rows)
        else:
            family_values = list(families)
            if len(family_values) != len(rows):
                raise ValueError("families must provide one value per lane")
        route_values = [None] * len(rows) if routes is None else list(routes)
        if len(route_values) != len(rows):
            raise ValueError("routes must provide one polyline per selected lane")
        for row, episode_seed, family, route_override in zip(
            rows, seed_values, family_values, route_values
        ):
            rng = np.random.default_rng(int(episode_seed))
            route = (
                self._make_route(rng, str(family))
                if route_override is None
                else np.asarray(route_override, dtype=np.float64)
            )
            if (
                route.ndim != 2
                or route.shape[1] != 2
                or not 2 <= len(route) <= self.max_waypoints
                or not np.isfinite(route).all()
            ):
                raise ValueError("each route must be finite [2..max_waypoints,2]")
            if route_override is not None:
                family = "custom"
            length = len(route)
            self.routes[row].fill(0.0)
            self.routes[row, :length] = route
            self.route_lengths[row] = length
            lengths = np.linalg.norm(np.diff(route, axis=0), axis=1)
            if np.any(lengths <= 1e-8):
                raise ValueError("route segments must have positive length")
            self.next_waypoint[row] = 1
            heading = math.atan2(route[1, 1] - route[0, 1], route[1, 0] - route[0, 0])
            self.pose[row] = (
                route[0, 0],
                route[0, 1],
                heading + rng.uniform(-math.radians(6), math.radians(6)),
                rng.uniform(-0.03, 0.03),
                rng.uniform(-0.02, 0.02),
                rng.uniform(-0.01, 0.01),
            )
            self.thrust_n[row] = 0.0
            self.elapsed_s[row] = 0.0
            self.episode_steps[row] = 0
            self.episode_generation[row] += 1
            self.completed[row] = self.timed_out[row] = False
            self.corners_reached[row] = 0
            self.segment_lengths[row].fill(0.0)
            self.segment_lengths[row, : length - 1] = lengths
            self.cumulative_lengths[row].fill(0.0)
            self.cumulative_lengths[row, 1:length] = np.cumsum(lengths)
            self.route_distance_m[row] = self.cumulative_lengths[row, length - 1]
            self.max_time_s[row] = min(
                300.0, max(45.0, 4.0 * self.route_distance_m[row] + 20.0)
            )
            self.cross_track_squared_sum[row] = 0.0
            self.cross_track_samples[row] = 0
            self.family[row] = str(family)
            self.seed[row] = int(episode_seed)
        self._record_cross_track(rows)
        return self.obs()

    def _active_geometry(self, rows=None):
        if rows is None:
            rows = np.arange(self.n)
        idx = np.minimum(self.next_waypoint[rows], self.route_lengths[rows] - 1)
        start, end = self.routes[rows, idx - 1], self.routes[rows, idx]
        vec = end - start
        seg_len = np.maximum(np.linalg.norm(vec, axis=1), 1e-9)
        tangent = vec / seg_len[:, None]
        relative = self.pose[rows, :2] - start
        along = np.einsum("ij,ij->i", relative, tangent)
        cross = tangent[:, 0] * relative[:, 1] - tangent[:, 1] * relative[:, 0]
        return idx, start, end, tangent, seg_len, along, cross

    def _total_progress(self):
        idx, _, _, _, seg_len, along, _ = self._active_geometry()
        rows = np.arange(self.n)
        progress = self.cumulative_lengths[rows, idx - 1] + np.clip(along, 0.0, seg_len)
        return np.where(self.completed, self.route_distance_m, progress)

    @staticmethod
    def _finite_distance(along, cross, length):
        extension = np.maximum(-along, np.maximum(along - length, 0.0))
        return np.hypot(cross, extension)

    def obs(self) -> np.ndarray:
        """Return normalized body-relative path and motion observations."""
        row = np.arange(self.n)
        idx, _, _, _, seg_len, along, cross = self._active_geometry()
        yaw, surge, sway, yaw_rate = self.pose[:, 2:].T
        c, s = np.cos(yaw), np.sin(yaw)
        future = np.zeros((self.n, LOOKAHEAD_WAYPOINTS, 2))
        for offset in range(LOOKAHEAD_WAYPOINTS):
            wp = np.minimum(idx + offset, self.route_lengths - 1)
            delta = self.routes[row, wp] - self.pose[:, :2]
            future[:, offset, 0] = (c * delta[:, 0] + s * delta[:, 1]) / 10.0
            future[:, offset, 1] = (-s * delta[:, 0] + c * delta[:, 1]) / 10.0
        turn_angle, next_distance = np.zeros(self.n), np.zeros(self.n)
        for i in range(self.n):
            nxt = idx[i] + 1
            if nxt < self.route_lengths[i]:
                a = self.routes[i, idx[i]] - self.routes[i, idx[i] - 1]
                b = self.routes[i, nxt] - self.routes[i, idx[i]]
                turn_angle[i] = math.atan2(a[0] * b[1] - a[1] * b[0], np.dot(a, b))
                next_distance[i] = np.linalg.norm(
                    self.routes[i, idx[i]] - self.pose[i, :2]
                )
        progress = self._total_progress()
        return np.column_stack(
            (
                future.reshape(self.n, -1),
                np.clip(cross / 5.0, -5.0, 5.0),
                np.clip((along - seg_len) / 5.0, -5.0, 5.0),
                np.sin(turn_angle),
                np.cos(turn_angle),
                np.clip(next_distance / 15.0, 0.0, 5.0),
                np.clip(surge / 1.0, -5.0, 5.0),
                np.clip(sway / 0.5, -5.0, 5.0),
                np.clip(yaw_rate, -5.0, 5.0),
                np.clip(progress / np.maximum(self.route_distance_m, 1e-9), 0.0, 1.2),
                np.clip((self.route_distance_m - progress) / 50.0, 0.0, 2.0),
            )
        ).astype(np.float32)

    def _integrate(self, commands_n):
        active = ~(self.completed | self.timed_out)
        for _ in range(self.integration_steps):
            x, y, yaw, surge, sway, yaw_rate = self.pose.T
            port, starboard = commands_n.T
            force, moment = port + starboard, THRUSTER_ARM_M * (starboard - port)
            cu = -self.m_v_kg * sway * yaw_rate
            cv = self.m_u_kg * surge * yaw_rate
            cr = (self.m_v_kg - self.m_u_kg) * surge * sway
            du = (
                force
                - cu
                - self.d_u_linear * surge
                - self.d_u_quadratic * np.abs(surge) * surge
            ) / self.m_u_kg
            dv = (
                -cv - self.d_v_linear * sway - self.d_v_quadratic * np.abs(sway) * sway
            ) / self.m_v_kg
            dr = (
                moment
                - cr
                - self.d_r_linear * yaw_rate
                - self.d_r_quadratic * np.abs(yaw_rate) * yaw_rate
            ) / self.m_r_kg_m2
            surge = np.where(active, surge + du * self.substep, surge)
            sway = np.where(active, sway + dv * self.substep, sway)
            yaw_rate = np.where(active, yaw_rate + dr * self.substep, yaw_rate)
            next_yaw = yaw + yaw_rate * self.substep
            next_x = (
                x + (surge * np.cos(next_yaw) - sway * np.sin(next_yaw)) * self.substep
            )
            next_y = (
                y + (surge * np.sin(next_yaw) + sway * np.cos(next_yaw)) * self.substep
            )
            self.pose[:, 0] = np.where(active, next_x, x)
            self.pose[:, 1] = np.where(active, next_y, y)
            self.pose[:, 2] = np.where(active, next_yaw, yaw)
            self.pose[:, 3] = surge
            self.pose[:, 4] = sway
            self.pose[:, 5] = yaw_rate

    def _record_cross_track(self, rows=None):
        rows = np.arange(self.n) if rows is None else rows
        _, _, _, _, seg_len, along, cross = self._active_geometry(rows)
        distance = self._finite_distance(along, cross, seg_len)
        active = ~(self.completed[rows] | self.timed_out[rows])
        self.cross_track_squared_sum[rows] += np.where(active, distance * distance, 0.0)
        self.cross_track_samples[rows] += active

    def step(self, actions):
        """Step the batch and return observation, reward, done mask, and info."""
        actions = np.asarray(actions, dtype=np.float64)
        if (
            actions.shape != (self.n, 2)
            or not np.isfinite(actions).all()
            or np.any(np.abs(actions) > 1.000001)
        ):
            raise ValueError(
                f"actions must be finite and in [-1,1], shape ({self.n},2)"
            )
        active_before = ~(self.completed | self.timed_out)
        self.thrust_n[active_before] = (
            np.clip(actions[active_before], -1.0, 1.0) * THRUST_LIMIT_N
        )
        self.thrust_n[~active_before] = 0.0
        before_progress = self._total_progress()
        old_pos = self.pose[:, :2].copy()
        self._integrate(self.thrust_n)
        self.elapsed_s[active_before] += self.dt
        self.episode_steps[active_before] += 1
        moved = self.pose[:, :2] - old_pos
        for _ in range(self.max_waypoints):
            idx, _, target, tangent, _, _, _ = self._active_geometry()
            delta = target - old_pos
            fraction = np.clip(
                np.einsum("ij,ij->i", delta, moved)
                / np.maximum(np.einsum("ij,ij->i", moved, moved), 1e-12),
                0.0,
                1.0,
            )
            closest = old_pos + fraction[:, None] * moved
            near = np.linalg.norm(closest - target, axis=1) <= self.gate_radius_m
            forward = np.einsum("ij,ij->i", moved, tangent) > 0.0
            reached = (
                active_before
                & ~self.completed
                & (self.next_waypoint < self.route_lengths)
                & near
                & forward
            )
            final = reached & (idx == self.route_lengths - 1)
            nonfinal = reached & ~final
            self.next_waypoint[nonfinal] += 1
            self.corners_reached[nonfinal] += 1
            self.completed[final] = True
            if not np.any(reached):
                break
        after_progress = self._total_progress()
        _, _, _, _, after_length, after_along, after_cross = self._active_geometry()
        after_distance = self._finite_distance(after_along, after_cross, after_length)
        self._record_cross_track()
        progress_delta = np.clip(after_progress - before_progress, -2.0, 2.0)
        tracking_cost = (
            0.18 * self.dt * np.minimum(4.0, after_distance**2) * active_before
        )
        reward = progress_delta - tracking_cost
        reward -= TIME_COST_PER_S * self.dt * active_before
        reward += FINISH_REWARD * (self.completed & active_before)
        self.timed_out |= (self.elapsed_s >= self.max_time_s) & ~self.completed
        done = self.completed | self.timed_out
        return self.obs(), reward.astype(np.float32), done.copy(), self.info(reward)

    def info(self, reward=None) -> dict:
        _, _, _, _, seg_len, along, cross = self._active_geometry()
        progress = self._total_progress()
        finite_error = self._finite_distance(along, cross, seg_len)
        out = {
            "family": self.family.copy(),
            "seed": self.seed.copy(),
            "pose": self.pose.copy(),
            "route": self.routes.copy(),
            "route_lengths": self.route_lengths.copy(),
            "next_waypoint": self.next_waypoint.copy(),
            "thrust_n": self.thrust_n.copy(),
            "time_s": self.elapsed_s.copy(),
            "episode_steps": self.episode_steps.copy(),
            "speed_m_s": np.linalg.norm(self.pose[:, 3:5], axis=1),
            "cross_track_m": finite_error,
            "signed_cross_track_m": cross,
            "active_segment_distance_m": finite_error,
            "along_track_m": along,
            "active_segment_length_m": seg_len,
            "progress_m": progress,
            "progress_fraction": np.clip(
                progress / np.maximum(self.route_distance_m, 1e-9), 0.0, 1.0
            ),
            "route_length_m": self.route_distance_m.copy(),
            "corners_reached": self.corners_reached.copy(),
            "completed": self.completed.copy(),
            "timed_out": self.timed_out.copy(),
            "rms_cross_track_m": np.sqrt(
                self.cross_track_squared_sum / np.maximum(self.cross_track_samples, 1)
            ),
        }
        if reward is not None:
            out["reward"] = np.asarray(reward).copy()
        return out

    def episode_metrics(self) -> dict:
        """Snapshot the current episode metrics before resetting a finished lane."""
        return self.info()
