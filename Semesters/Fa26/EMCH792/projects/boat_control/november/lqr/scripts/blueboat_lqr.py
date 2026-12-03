#!/usr/bin/env python3
"""Physics-derived BlueBoat line regulator with GPS and gyro feedback."""

import json
import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import expm, solve_discrete_are

SAMPLE_S = 0.05
TRIM_SPEED_M_S = 1.0
GPS_MAX_AGE_S = 0.30
GYRO_MAX_AGE_S = 0.15
MIN_THRUST_N = -20.0
MAX_THRUST_N = 40.0

Matrix = NDArray[np.float64]
ErrorState = tuple[float, float, float, float, float]


@dataclass(frozen=True)
class LQRDesign:
    a_cont: Matrix
    b_cont: Matrix
    a_discrete: Matrix
    b_discrete: Matrix
    q: Matrix
    r: Matrix
    k: Matrix
    allocation: Matrix
    trim: Matrix
    poles: NDArray[np.complex128]

    def as_dict(self) -> dict[str, object]:
        return {
            "sample_s": SAMPLE_S,
            "trim_speed_m_s": TRIM_SPEED_M_S,
            "state_order": [
                "cross_track_m",
                "heading_error_rad",
                "surge_error_m_s",
                "sway_m_s",
                "yaw_rate_rad_s",
            ],
            "input_order": ["force_delta_n", "yaw_moment_delta_nm"],
            "a_cont": self.a_cont.tolist(),
            "b_cont": self.b_cont.tolist(),
            "a_discrete": self.a_discrete.tolist(),
            "b_discrete": self.b_discrete.tolist(),
            "q": self.q.tolist(),
            "r": self.r.tolist(),
            "k": self.k.tolist(),
            "allocation": self.allocation.tolist(),
            "trim_force_moment": self.trim.tolist(),
            "trim_thrusters_n": np.linalg.solve(self.allocation, self.trim).tolist(),
            "thrust_limits_n": [MIN_THRUST_N, MAX_THRUST_N],
            "closed_loop_poles": [[pole.real, pole.imag] for pole in self.poles],
        }


def design() -> LQRDesign:
    """Discretize the calm-water model at trim and solve the discrete LQR."""
    # Hull properties and force laws from docs/blueboat_planar_model.typ.
    mass, yaw_inertia = 25.505939, 4.384706
    center_x, center_y = 0.009952, 0.000383
    port_arm = 0.294397 - center_y
    starboard_arm = 0.294396 + center_y
    linear_drag, quadratic_drag, sway_drag, yaw_drag = 8.0, 2.0, 35.0, 8.0
    speed = TRIM_SPEED_M_S
    drag_slope = linear_drag + 2 * quadratic_drag * speed
    trim = np.array([speed * (linear_drag + quadratic_drag * speed), 0.0])
    allocation = np.array([[1.0, 1.0], [-port_arm, starboard_arm]])
    a_cont = np.array(
        [
            [0, speed, 0, 1, 0],
            [0, 0, 0, 0, 1],
            [0, 0, -drag_slope / mass, 0, -drag_slope * center_y / mass],
            [0, 0, 0, -sway_drag / mass, -speed + sway_drag * center_x / mass],
            [0, 0, 0, 0, -yaw_drag / yaw_inertia],
        ]
    )
    b_cont = np.zeros((5, 2))
    b_cont[2, 0], b_cont[4, 1] = 1 / mass, 1 / yaw_inertia
    # Augmented exponential integrates the held inputs without inverting A.
    augmented = np.zeros((7, 7))
    augmented[:5, :5], augmented[:5, 5:] = a_cont, b_cont
    sampled = expm(augmented * SAMPLE_S)
    a_discrete, b_discrete = sampled[:5, :5], sampled[:5, 5:]
    # Normalize by nominal error and input scales before weighting each channel.
    state_scales = np.array([0.75, math.radians(25), 0.35, 0.35, 0.50])
    input_scales = np.array([20.0, 5.0])
    q, r = np.diag(state_scales**-2), np.diag(input_scales**-2)
    p = solve_discrete_are(a_discrete, b_discrete, q, r)
    bt_p = b_discrete.T @ p
    k = np.linalg.solve(r + bt_p @ b_discrete, bt_p @ a_discrete)
    poles = np.asarray(np.linalg.eigvals(a_discrete - b_discrete @ k), dtype=complex)
    return LQRDesign(
        a_cont, b_cont, a_discrete, b_discrete, q, r, k, allocation, trim, poles
    )


def _wrap(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def _valid_coordinates(latitude_deg: float, longitude_deg: float) -> bool:
    return -90 <= latitude_deg <= 90 and -180 <= longitude_deg <= 180


def _ecef(latitude_rad: float, longitude_rad: float) -> Matrix:
    """Position on the WGS84 ellipsoid for a horizontal navigation fix."""
    major_axis_m = 6378137.0
    flattening = 1 / 298.257223563
    eccentricity_sq = flattening * (2 - flattening)
    latitude_sin = math.sin(latitude_rad)
    radius_m = major_axis_m / math.sqrt(1 - eccentricity_sq * latitude_sin**2)
    horizontal_m = radius_m * math.cos(latitude_rad)
    return np.array(
        [
            horizontal_m * math.cos(longitude_rad),
            horizontal_m * math.sin(longitude_rad),
            radius_m * (1 - eccentricity_sq) * latitude_sin,
        ]
    )


@dataclass(frozen=True)
class GPSFix:
    stamp_s: float
    east_m: float
    north_m: float
    velocity_east_m_s: float
    velocity_north_m_s: float


@dataclass(frozen=True)
class ControlOutput:
    port_n: float = 0.0
    starboard_n: float = 0.0
    ready: bool = False
    reason: str = ""
    state: ErrorState | None = None
    saturated: bool = False
    east_m: float | None = None
    north_m: float | None = None
    heading_rad: float | None = None
    gps_age_s: float | None = None
    gyro_age_s: float | None = None


class LineLQR:
    """Single-loop controller using timestamped GPS and body-z gyro messages."""

    def __init__(
        self,
        *,
        latitude_deg: float,
        longitude_deg: float,
        heading_rad: float,
        launch_heading_rad: float,
        gyro_bias_rad_s: float | None = None,
        calibration_s: float = 0.5,
    ):
        if not _valid_coordinates(latitude_deg, longitude_deg):
            raise ValueError("Reference latitude and longitude must be in degrees.")
        if not all(
            math.isfinite(v) for v in (heading_rad, launch_heading_rad, calibration_s)
        ):
            raise ValueError("Headings and calibration duration must be finite.")
        if calibration_s <= 0:
            raise ValueError("Calibration duration must be positive.")
        if gyro_bias_rad_s is not None and not math.isfinite(gyro_bias_rad_s):
            raise ValueError("Configured gyro bias must be finite.")
        latitude, longitude = map(math.radians, (latitude_deg, longitude_deg))
        self._origin = _ecef(latitude, longitude)
        sin_lat, cos_lat = math.sin(latitude), math.cos(latitude)
        sin_lon, cos_lon = math.sin(longitude), math.cos(longitude)
        self._enu = np.array(
            [
                [-sin_lon, cos_lon, 0],
                [-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat],
            ]
        )
        self.design = design()
        self._reference_heading = _wrap(heading_rad)
        self._heading = _wrap(launch_heading_rad)
        self._bias = gyro_bias_rad_s
        self._calibration_s = calibration_s
        self._calibration_start: float | None = None
        self._calibration_integral = 0.0
        self._gyro_stamp: float | None = None
        self._gyro_rate = 0.0
        self._lost_heading = False
        self._gps: GPSFix | None = None

    def update_gps(
        self,
        stamp_s: float,
        latitude_deg: float,
        longitude_deg: float,
        velocity_east_m_s: float,
        velocity_north_m_s: float,
    ) -> None:
        if not _valid_coordinates(latitude_deg, longitude_deg) or not all(
            math.isfinite(v) for v in (stamp_s, velocity_east_m_s, velocity_north_m_s)
        ):
            return
        if self._gps is not None and stamp_s <= self._gps.stamp_s:
            return
        fix = _ecef(math.radians(latitude_deg), math.radians(longitude_deg))
        east, north = self._enu @ (fix - self._origin)
        self._gps = GPSFix(
            stamp_s, float(east), float(north), velocity_east_m_s, velocity_north_m_s
        )

    def update_gyro(self, stamp_s: float, yaw_rate_rad_s: float) -> None:
        if not math.isfinite(stamp_s) or not math.isfinite(yaw_rate_rad_s):
            return
        if self._gyro_stamp is None:
            self._calibration_start = stamp_s
        else:
            dt = stamp_s - self._gyro_stamp
            if dt <= 0:
                return
            if dt > GYRO_MAX_AGE_S:
                # A fresh rate cannot reconstruct the heading across a dropout.
                self._lost_heading = True
            average_rate = 0.5 * (self._gyro_rate + yaw_rate_rad_s)
            if self._bias is None:
                self._calibration_integral += average_rate * dt
                assert self._calibration_start is not None
                elapsed = stamp_s - self._calibration_start
                if elapsed >= self._calibration_s:
                    self._bias = self._calibration_integral / elapsed
            else:
                self._heading = _wrap(self._heading + (average_rate - self._bias) * dt)
        self._gyro_stamp = stamp_s
        self._gyro_rate = yaw_rate_rad_s

    def step(self, now_s: float) -> ControlOutput:
        if not math.isfinite(now_s):
            return ControlOutput(reason="invalid_clock")
        if self._gyro_stamp is None:
            return ControlOutput(reason="awaiting_gyro")
        gyro_age = now_s - self._gyro_stamp
        if gyro_age > GYRO_MAX_AGE_S:
            self._lost_heading = True
        if self._lost_heading:
            return ControlOutput(reason="gyro_heading_lost", gyro_age_s=gyro_age)
        if self._gps is None:
            return ControlOutput(reason="awaiting_gps", gyro_age_s=gyro_age)
        gps_age = now_s - self._gps.stamp_s
        if gyro_age < -1e-9 or gps_age < -1e-9:
            return ControlOutput(
                reason="future_sample", gps_age_s=gps_age, gyro_age_s=gyro_age
            )
        if gps_age > GPS_MAX_AGE_S:
            return ControlOutput(
                reason="gps_stale", gps_age_s=gps_age, gyro_age_s=gyro_age
            )
        if self._bias is None:
            return ControlOutput(
                reason="calibrating_gyro", gps_age_s=gps_age, gyro_age_s=gyro_age
            )

        yaw_rate = self._gyro_rate - self._bias
        heading = _wrap(self._heading + yaw_rate * gyro_age)
        east_speed, north_speed = (
            self._gps.velocity_east_m_s,
            self._gps.velocity_north_m_s,
        )
        east = self._gps.east_m + east_speed * gps_age
        north = self._gps.north_m + north_speed * gps_age
        cos_heading, sin_heading = math.cos(heading), math.sin(heading)
        surge = cos_heading * east_speed + sin_heading * north_speed
        sway = -sin_heading * east_speed + cos_heading * north_speed
        cross_track = (
            -math.sin(self._reference_heading) * east
            + math.cos(self._reference_heading) * north
        )
        state = (
            cross_track,
            _wrap(heading - self._reference_heading),
            surge - TRIM_SPEED_M_S,
            sway,
            yaw_rate,
        )
        requested = np.linalg.solve(
            self.design.allocation,
            self.design.trim - self.design.k @ state,
        )
        if not np.all(np.isfinite(requested)):
            return ControlOutput(
                reason="invalid_command", gps_age_s=gps_age, gyro_age_s=gyro_age
            )
        bounded = np.clip(requested, MIN_THRUST_N, MAX_THRUST_N)
        return ControlOutput(
            port_n=float(bounded[0]),
            starboard_n=float(bounded[1]),
            ready=True,
            reason="tracking",
            state=state,
            saturated=bool(np.any(requested != bounded)),
            east_m=east,
            north_m=north,
            heading_rad=heading,
            gps_age_s=gps_age,
            gyro_age_s=gyro_age,
        )


if __name__ == "__main__":
    print(json.dumps(design().as_dict(), indent=2))
