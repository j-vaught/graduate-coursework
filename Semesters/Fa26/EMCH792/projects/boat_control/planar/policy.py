from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.distributions import Normal

from .planar_route_hydro import PlanarRouteBatch

FAMILIES = ("straight", "gentle", "hard", "multi", "survey")


class ActorCritic(nn.Module):
    obs_mean: torch.Tensor
    obs_scale: torch.Tensor

    def __init__(self, observation_size: int):
        super().__init__()
        self.actor = self._mlp(observation_size, 2, output_gain=0.025)
        self.critic = self._mlp(observation_size, 1, output_gain=1.0)
        self.log_std = nn.Parameter(torch.full((2,), -1.65))
        self.register_buffer("obs_mean", torch.zeros(observation_size))
        self.register_buffer("obs_scale", torch.ones(observation_size))

    @staticmethod
    def _mlp(input_size: int, output_size: int, output_gain: float) -> nn.Sequential:
        output = nn.Linear(128, output_size)
        layers = nn.Sequential(
            nn.Linear(input_size, 128),
            nn.Tanh(),
            nn.Linear(128, 128),
            nn.Tanh(),
            output,
        )
        for layer in layers:
            if isinstance(layer, nn.Linear):
                nn.init.orthogonal_(layer.weight, gain=2**0.5)
                nn.init.zeros_(layer.bias)
        nn.init.orthogonal_(output.weight, gain=output_gain)
        return layers

    def features(self, obs: torch.Tensor) -> torch.Tensor:
        return ((obs - self.obs_mean) / self.obs_scale).clamp(-10, 10)

    def distribution(self, obs: torch.Tensor) -> Normal:
        return Normal(self.actor(self.features(obs)), self.log_std.clamp(-3.5, 0).exp())

    def value(self, obs: torch.Tensor) -> torch.Tensor:
        return self.critic(self.features(obs)).squeeze(-1)

    @torch.no_grad()
    def act(self, observations: np.ndarray) -> np.ndarray:
        tensor = torch.as_tensor(
            observations, dtype=torch.float32, device=self.obs_mean.device
        )
        return self.actor(self.features(tensor)).tanh().cpu().numpy()


def load_policy(path: str | Path, device: str = "cpu") -> ActorCritic:
    payload = torch.load(path, map_location="cpu", weights_only=True)
    model = ActorCritic(payload["observation_size"]).to(device)
    model.load_state_dict(payload["model"])
    return model.eval()


def save(
    path: Path,
    model: ActorCritic,
    stage: str,
    update: int,
    metrics: dict,
    training_state: dict | None = None,
) -> None:
    pending = path.with_suffix(".tmp")
    torch.save(
        {
            "model": model.state_dict(),
            "observation_size": len(model.obs_mean),
            "stage": stage,
            "update": update,
            "metrics": metrics,
            "training_state": training_state,
        },
        pending,
    )
    os.replace(pending, path)


def reset_batch(
    env: PlanarRouteBatch,
    rng: np.random.Generator,
    indices: np.ndarray | None = None,
) -> np.ndarray:
    count = len(env.pose) if indices is None else len(indices)
    seeds = rng.integers(0, 2**31, size=count)
    families = rng.choice(FAMILIES, size=count)
    return env.reset(indices=indices, seeds=seeds, families=families)
