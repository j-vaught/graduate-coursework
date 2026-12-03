"""Recreate the three guided-MPC demonstration rounds used to initialize PPO."""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import torch
from torch.nn import functional as F

from .planar_route_hydro import PlanarRouteBatch
from .policy import ActorCritic, load_policy, reset_batch, save
from .run import CONFIG, ROOT, Controller, make_controller


def collect(
    model: ActorCritic,
    teacher: Controller,
    rng: np.random.Generator,
    count: int,
    steps: int,
    teacher_share: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Label both teacher-driven and student-driven routes with MPC's actions."""
    env = PlanarRouteBatch(count)
    obs = reset_batch(env, rng)
    observations = np.empty((steps, count, obs.shape[1]), dtype=np.float32)
    actions = np.empty((steps, count, 2), dtype=np.float32)
    weights = np.empty((steps, count), dtype=np.float32)
    teacher_lanes = rng.random(count) < teacher_share
    for tick in range(steps):
        target = teacher(env)
        observations[tick] = obs
        actions[tick] = target
        turning = ((obs[:, 9] < 0.94) & (obs[:, 7] > -0.45)) | (
            np.abs(obs[:, 13]) > 0.21
        )
        weights[tick] = np.where(turning, 2.0, 1.0)
        behavior = (
            target
            if teacher_share == 1.0
            else np.where(teacher_lanes[:, None], target, model.act(obs))
        )
        command = np.clip(behavior + rng.normal(0, 0.035, behavior.shape), -1, 1)
        obs, _, finished, _ = env.step(command)
        finished_rows = np.flatnonzero(finished)
        if finished_rows.size:
            obs = reset_batch(env, rng, finished_rows)
            teacher_lanes[finished] = rng.random(finished_rows.size) < teacher_share
    return (
        observations.reshape(-1, obs.shape[1]),
        actions.reshape(-1, 2),
        weights.ravel(),
    )


def fit(model: ActorCritic, records: list, epochs: int, lr: float) -> float:
    observations, targets, weights = (
        torch.as_tensor(np.concatenate(column), device=model.obs_mean.device)
        for column in zip(*records)
    )
    features = model.features(observations)
    optimizer = torch.optim.AdamW(model.actor.parameters(), lr=lr, weight_decay=1e-5)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, T_max=epochs, eta_min=lr / 8
    )
    loss = torch.zeros((), device=features.device)
    for _ in range(epochs):
        for batch in torch.randperm(len(features), device=features.device).split(512):
            predicted = model.actor(features[batch]).tanh()
            errors = F.smooth_l1_loss(
                predicted, targets[batch], beta=0.1, reduction="none"
            ).mean(dim=1)
            loss = (weights[batch] * errors).mean()
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.actor.parameters(), 1.0)
            optimizer.step()
        scheduler.step()
    return float(loss.detach())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", required=True, type=Path, help="New checkpoint directory"
    )
    parser.add_argument(
        "--start", type=Path, default=ROOT / CONFIG["training_reference"]
    )
    parser.add_argument("--envs", type=int, default=72)
    parser.add_argument("--steps", type=int, default=230)
    parser.add_argument("--epochs", type=int, default=25)
    parser.add_argument("--rounds", type=int, choices=range(1, 4), default=3)
    parser.add_argument(
        "--device", default="cpu", help="Use cuda for the original training device"
    )
    parser.add_argument("--seed", type=int, default=792580)
    args = parser.parse_args()
    if min(args.envs, args.steps, args.epochs) < 1:
        parser.error("--envs, --steps, and --epochs must be positive")
    torch.set_num_threads(1)
    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    teacher = make_controller("mpc")
    model = load_policy(args.start, args.device)
    args.output.mkdir(parents=True, exist_ok=False)
    records = []
    for index, teacher_share in enumerate((1.0, 0.4, 0.25)[: args.rounds], start=1):
        records.append(
            collect(model, teacher, rng, args.envs, args.steps, teacher_share)
        )
        loss = fit(model, records, args.epochs, 0.00035 if index == 1 else 0.00022)
        samples = sum(len(record[0]) for record in records)
        save(
            args.output / f"imitation-{index:02d}.pt",
            model,
            "mpc-imitation",
            index,
            {"samples": samples, "loss": loss},
        )
        print(
            f"Round {index}: {samples:,} labeled thrust pairs, loss {loss:.6g}",
            flush=True,
        )


if __name__ == "__main__":
    main()
