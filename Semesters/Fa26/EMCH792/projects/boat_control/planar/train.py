"""Fine-tune a deterministic calm-water route actor for path precision with PPO."""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import time
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import torch
from torch import nn

from .planar_route_hydro import PlanarRouteBatch
from .policy import (
    FAMILIES,
    ActorCritic,
    load_policy,
    reset_batch,
    save,
)
from .run import CONFIG, ROOT

SELECTION_SEED = 0x92000000
DEFAULT_TIME_COST_S = 0.004
BALANCED_ACTIVE_WEIGHT = 0.20
BALANCED_ERROR_LIMIT = 1.03


def adjacent_distance(env: PlanarRouteBatch, current: np.ndarray) -> np.ndarray:
    """Measure finite path distance on either side of an already opened gate."""
    rows = np.arange(env.n)
    index = np.maximum(env.next_waypoint - 1, 1)
    start = env.routes[rows, index - 1]
    leg = env.routes[rows, index] - start
    relative = env.pose[:, :2] - start
    fraction = np.einsum("ij,ij->i", relative, leg) / np.einsum("ij,ij->i", leg, leg)
    previous = np.linalg.norm(relative - np.clip(fraction, 0, 1)[:, None] * leg, axis=1)
    return np.minimum(current, previous)


def score(model: ActorCritic, args: argparse.Namespace) -> dict:
    families = np.repeat(FAMILIES, args.score_per_family)
    count = len(families)
    env = PlanarRouteBatch(count)
    observations = env.reset(seeds=np.arange(count) + SELECTION_SEED, families=families)
    done = np.zeros(count, dtype=bool)
    distances_squared = np.zeros(count)
    samples = np.ones(count, dtype=int)
    for _ in range(1201):
        active_before = ~done
        observations, _, done, info = env.step(model.act(observations))
        distances = adjacent_distance(env, info["active_segment_distance_m"])
        # An arrived lane is excluded; a lane timing out kept its last sample.
        active = active_before & ~info["completed"]
        distances_squared += active * distances**2
        samples += active
        if done.all():
            break
    if not done.all():
        raise RuntimeError("Development horizons exceeded 1,200 simulation ticks")
    geometry = np.sqrt(distances_squared / samples)
    return {
        "completion": float(info["completed"].mean()),
        "progress": float(info["progress_fraction"].mean()),
        "rms_m": float(info["rms_cross_track_m"].mean()),
        "adjacent_rms_m": float(geometry.mean()),
        "mean_sec": float(info["time_s"].mean()),
        "families": {
            name: {
                "finished": int(info["completed"][families == name].sum()),
                "routes": args.score_per_family,
                "rms_m": float(info["rms_cross_track_m"][families == name].mean()),
                "adjacent_rms_m": float(geometry[families == name].mean()),
            }
            for name in FAMILIES
        },
    }


def precision_step(
    env: PlanarRouteBatch,
    actions: np.ndarray,
    rng: np.random.Generator,
    tracking_weight: float,
    time_cost_s: float = DEFAULT_TIME_COST_S,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Use signed ordered progress, finite-segment error, and completion."""
    before = env._total_progress()
    obs, _, done, info = env.step(actions)
    progress = np.clip(info["progress_m"] - before, -2.0, 2.0)
    distance = info["active_segment_distance_m"]
    active_error = np.minimum(distance**2, 4.0)
    geometric_error = np.minimum(adjacent_distance(env, distance) ** 2, 4.0)
    squared_error = (
        BALANCED_ACTIVE_WEIGHT * active_error
        + (1.0 - BALANCED_ACTIVE_WEIGHT) * geometric_error
    )
    reward = (
        0.12 * progress
        - tracking_weight * env.dt * squared_error
        - time_cost_s * env.dt
        + 0.50 * info["completed"]
        - 0.50 * info["timed_out"]
    )
    indices = np.flatnonzero(done)
    if len(indices):
        obs = reset_batch(env, rng, indices)
    return obs, reward.astype(np.float32), done


def rank(
    metrics: dict, time_limit_s: float, balanced_reference: dict | None = None
) -> tuple[float, ...]:
    feasibility = (
        metrics["completion"],
        metrics["progress"],
        float(metrics["mean_sec"] <= time_limit_s),
    )
    if balanced_reference is None:
        return (
            *feasibility,
            -metrics.get("adjacent_rms_m", metrics["rms_m"]),
            -metrics["mean_sec"],
        )

    active_ratio = metrics["rms_m"] / balanced_reference["rms_m"]
    geometric_ratio = metrics["adjacent_rms_m"] / balanced_reference["adjacent_rms_m"]
    return (
        *feasibility,
        float(max(active_ratio, geometric_ratio) <= BALANCED_ERROR_LIMIT),
        -(active_ratio + geometric_ratio),
        -metrics["mean_sec"],
    )


def update_policy(
    model: ActorCritic,
    optimizer: torch.optim.Optimizer,
    observations: np.ndarray,
    actions: np.ndarray,
    old_logps: np.ndarray,
    advantages: np.ndarray,
    targets: np.ndarray,
) -> float:
    device = model.obs_mean.device
    n = len(advantages)
    normalized = (advantages - advantages.mean()) / max(advantages.std(), 1e-7)
    inputs, latent, old_logps_t, adv, returns = (
        torch.as_tensor(data, device=device)
        for data in (observations, actions, old_logps, normalized, targets)
    )
    kl = 0.0
    for _ in range(4):
        batch_kls = []
        for idx in torch.randperm(n, device=device).split(1024):
            distribution = model.distribution(inputs[idx])
            log_ratio = (
                distribution.log_prob(latent[idx]).sum(dim=-1) - old_logps_t[idx]
            )
            ratio = log_ratio.exp()
            clipped = ratio.clamp(0.88, 1.12)
            policy_loss = -torch.minimum(ratio * adv[idx], clipped * adv[idx]).mean()
            value_loss = (model.value(inputs[idx]) - returns[idx]).square().mean()
            optimizer.zero_grad()
            (policy_loss + 0.5 * value_loss).backward()
            nn.utils.clip_grad_norm_(model.parameters(), 0.7)
            optimizer.step()
            batch_kls.append(((ratio - 1) - log_ratio).mean().detach())
        kl = float(torch.stack(batch_kls).mean())
        if kl > 0.005:
            break
    return kl


def emit(metrics: dict) -> None:
    print(json.dumps(metrics, sort_keys=True), flush=True)


def train(args: argparse.Namespace) -> None:
    started = time.monotonic()
    torch.set_num_threads(1)
    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    env = PlanarRouteBatch(args.envs)
    model = load_policy(args.warm_from, args.device)
    device = model.obs_mean.device
    optimizer = torch.optim.Adam(
        [
            {
                "params": list(model.actor.parameters()) + [model.log_std],
                "lr": args.actor_lr,
            },
            {"params": model.critic.parameters(), "lr": 6e-4},
        ],
        eps=1e-5,
    )
    latest = args.output / "latest.pt"
    update = 0
    balanced_reference = None
    if latest.exists():
        payload = torch.load(latest, map_location="cpu", weights_only=True)
        state = payload["training_state"]
        model.load_state_dict(payload["model"])
        optimizer.load_state_dict(state["optimizer"])
        rng.bit_generator.state = state["numpy_rng"]
        torch.set_rng_state(state["torch_rng"])
        if device.type == "cuda":
            torch.cuda.set_rng_state(state["cuda_rng"], device)
        update = payload["update"]
        time_limit_s = state["time_limit_s"]
        best_rank = tuple(state["best_rank"])
        balanced_reference = state.get("balanced_reference")
    else:
        reference_model = (
            model
            if args.reference is None
            else load_policy(args.reference, args.device)
        )
        reference = score(reference_model, args)
        balanced_reference = reference
        time_limit_s = reference["mean_sec"] * args.time_factor
        best_rank = rank(reference, time_limit_s, balanced_reference)
        save(
            args.output / "best.pt",
            reference_model,
            "precision reference",
            0,
            reference,
        )
        emit({"reference": reference, "selection_time_limit_s": time_limit_s})
        with torch.no_grad():
            model.log_std.fill_(args.start_log_std)
            for module in model.critic.modules():
                if isinstance(module, nn.Linear):
                    nn.init.orthogonal_(module.weight)
                    nn.init.zeros_(module.bias)

    width = env.observation_size
    shape = (args.steps, args.envs)
    observations = np.empty((*shape, width), dtype=np.float32)
    actions = np.empty((*shape, 2), dtype=np.float32)
    logps = np.empty(shape, dtype=np.float32)
    values = np.empty(shape, dtype=np.float32)
    rewards = np.empty(shape, dtype=np.float32)
    dones = np.empty(shape, dtype=bool)
    advantages = np.empty(shape, dtype=np.float32)
    obs = reset_batch(env, rng, None)
    while update < args.updates:
        update += 1
        with torch.no_grad():
            for tick in range(args.steps):
                observations[tick] = obs
                inputs = torch.as_tensor(obs, device=device)
                dist = model.distribution(inputs)
                latent = dist.sample()
                actions[tick] = latent.cpu().numpy()
                values[tick] = model.value(inputs).cpu().numpy()
                logps[tick] = dist.log_prob(latent).sum(dim=-1).cpu().numpy()
                obs, rewards[tick], dones[tick] = precision_step(
                    env,
                    latent.tanh().cpu().numpy(),
                    rng,
                    args.tracking_weight,
                    args.time_cost_s,
                )
            last = model.value(torch.as_tensor(obs, device=device)).cpu().numpy()
        running = np.zeros(args.envs, dtype=np.float32)
        for tick in range(args.steps - 1, -1, -1):
            mask = ~dones[tick]
            delta = rewards[tick] + args.gamma * last * mask - values[tick]
            running = delta + args.gamma * args.gae_lambda * mask * running
            advantages[tick] = running
            last = values[tick]
        model.train()
        kl = update_policy(
            model,
            optimizer,
            observations.reshape(-1, width),
            actions.reshape(-1, 2),
            logps.ravel(),
            advantages.ravel(),
            (advantages + values).ravel(),
        )
        if update == 1 or update % args.eval_every == 0 or update == args.updates:
            model.eval()
            metrics = score(model, args)
            candidate_rank = rank(metrics, time_limit_s, balanced_reference)
            within_time_limit = metrics["mean_sec"] <= time_limit_s
            improved = within_time_limit and candidate_rank > best_rank
            if improved:
                best_rank = candidate_rank
            metrics.update(
                {
                    "update": update,
                    "approx_kl": kl,
                    "training_reward_per_step": float(rewards.mean()),
                    "interactions": args.steps * args.envs * update,
                    "training_sec_since_start": time.monotonic() - started,
                    "development_best": improved,
                    "within_time_limit": within_time_limit,
                }
            )
            state = {
                "optimizer": optimizer.state_dict(),
                "numpy_rng": rng.bit_generator.state,
                "torch_rng": torch.get_rng_state(),
                "cuda_rng": (
                    torch.cuda.get_rng_state(device) if device.type == "cuda" else None
                ),
                "best_rank": best_rank,
                "time_limit_s": time_limit_s,
                "balanced_reference": balanced_reference,
            }
            save(latest, model, "precision PPO", update, metrics, state)
            if improved:
                save(args.output / "best.pt", model, "precision PPO", update, metrics)
            emit(metrics)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    defaults = CONFIG["training"]
    parser.add_argument(
        "--warm-from", type=Path, default=ROOT / CONFIG["training_start"]
    )
    parser.add_argument(
        "--reference", type=Path, default=ROOT / CONFIG["training_reference"]
    )
    parser.add_argument("--device", default="cpu")
    parser.add_argument(
        "--updates",
        type=int,
        default=3900,
        help="Total PPO updates, including resumed updates",
    )
    parser.add_argument("--seed", type=int, default=defaults["seed"])
    parser.add_argument("--envs", type=int, default=defaults["envs"])
    parser.add_argument("--steps", type=int, default=defaults["steps"])
    parser.add_argument("--eval-every", type=int, default=defaults["evaluation_every"])
    parser.add_argument(
        "--score-per-family", type=int, default=defaults["score_routes_per_family"]
    )
    parser.add_argument("--actor-lr", type=float, default=defaults["actor_lr"])
    parser.add_argument("--gamma", type=float, default=defaults["gamma"])
    parser.add_argument("--gae-lambda", type=float, default=defaults["gae_lambda"])
    parser.add_argument(
        "--tracking-weight", type=float, default=defaults["tracking_weight"]
    )
    parser.add_argument("--time-factor", type=float, default=defaults["time_factor"])
    parser.add_argument("--time-cost-s", type=float, default=defaults["time_cost_s"])
    parser.add_argument(
        "--start-log-std", type=float, default=defaults["start_log_std"]
    )
    # These fields identify the archived curriculum and make saved configs comparable.
    parser.set_defaults(
        tracking_geometry="balanced", turn_start_share=0.0, shallow_route_share=0.0
    )
    args = parser.parse_args(argv)
    if min(args.envs, args.steps, args.eval_every, args.score_per_family) < 1:
        parser.error("environment, rollout, and evaluation counts must be positive")
    if args.updates < 1:
        parser.error("updates must be positive")
    if args.tracking_weight <= 0 or args.time_factor <= 0:
        parser.error("tracking weight and the reference time factor must be positive")
    if not math.isfinite(args.time_cost_s) or args.time_cost_s < 0:
        parser.error("time cost must be finite and nonnegative")
    return args


def main() -> None:
    args = parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / ".trainer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        config_path = args.output / "config.json"
        config = {
            key: str(value) if isinstance(value, Path) else value
            for key, value in vars(args).items()
            if key not in ("output", "updates")
        }
        if config_path.exists():
            prior = json.loads(config_path.read_text())
            prior.setdefault("tracking_geometry", "active")
            prior.setdefault("reference", None)
            prior.setdefault("time_cost_s", DEFAULT_TIME_COST_S)
            prior.setdefault("turn_start_share", 0.0)
            prior.setdefault("shallow_route_share", 0.0)
            if prior != config:
                raise ValueError("Use a new output directory for different settings")
        else:
            temp = config_path.with_suffix(".tmp")
            temp.write_text(json.dumps(config, indent=2) + "\n")
            os.replace(temp, config_path)
        train(args)


if __name__ == "__main__":
    main()
