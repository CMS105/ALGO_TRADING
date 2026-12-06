"""
core/rl/policy.py — Action space definitions, Double DQN neural policy (PyTorch CPU),
and rule-based / NO_TRADE evaluation baselines with strict legal action masking.
"""

from __future__ import annotations

import os
import random
from collections import deque
from enum import IntEnum
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

try:
    import torch
    import torch.nn as nn
    import torch.optim as optim
except (ImportError, OSError) as exc:  # PyTorch is optional for the web/API runtime.
    torch = None  # type: ignore[assignment]
    nn = None  # type: ignore[assignment]
    optim = None  # type: ignore[assignment]
    TORCH_AVAILABLE = False
    TORCH_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"
else:
    TORCH_AVAILABLE = True
    TORCH_IMPORT_ERROR = None


def _require_torch() -> None:
    if not TORCH_AVAILABLE:
        detail = f" ({TORCH_IMPORT_ERROR})" if TORCH_IMPORT_ERROR else ""
        raise RuntimeError(
            "PyTorch is an optional dependency and is not available in this environment. "
            "The DHANVIX web/API runtime can operate without it; RL training and neural "
            f"inference are disabled until PyTorch is installed in a compatible worker{detail}."
        )


from core.rl.observation import OBSERVATION_DIM, OBSERVATION_SCHEMA_VERSION
from core.strategy_engine import CORE_STRATEGY_VERSIONS, evaluate_raw_strategy_at_bar


class RLAction(IntEnum):
    LONG = 0
    SHORT = 1
    NO_TRADE = 2
    HOLD = 3
    EXIT = 4
    SELECT_LONG_CANDIDATE = 0
    SELECT_SHORT_CANDIDATE = 1


ACTION_NAMES: List[str] = ["LONG", "SHORT", "NO_TRADE", "HOLD", "EXIT"]
SELECTOR_ACTION_NAMES: List[str] = ["SELECT_LONG_CANDIDATE", "SELECT_SHORT_CANDIDATE", "NO_TRADE", "HOLD", "EXIT"]
ACTION_COUNT = len(ACTION_NAMES)


def legal_action_indices(
    has_position: bool,
    can_open_trade: bool,
    force_exit_now: bool = False,
    has_long_candidate: bool = True,
    has_short_candidate: bool = True,
) -> List[int]:
    """
    Return legal discrete action indices obeying position state, cash-equity risk limits,
    and eligible deterministic candidate setups.
    """
    if has_position:
        if force_exit_now:
            return [int(RLAction.EXIT)]
        return [int(RLAction.HOLD), int(RLAction.EXIT)]
    legal = [int(RLAction.NO_TRADE)]
    if can_open_trade:
        if has_short_candidate:
            legal.insert(0, int(RLAction.SHORT))
        if has_long_candidate:
            legal.insert(0, int(RLAction.LONG))
    return legal


def legal_action_mask(
    has_position: bool,
    can_open_trade: bool,
    force_exit_now: bool = False,
    has_long_candidate: bool = True,
    has_short_candidate: bool = True,
) -> np.ndarray:
    mask = np.zeros(ACTION_COUNT, dtype=bool)
    for idx in legal_action_indices(
        has_position=has_position,
        can_open_trade=can_open_trade,
        force_exit_now=force_exit_now,
        has_long_candidate=has_long_candidate,
        has_short_candidate=has_short_candidate,
    ):
        mask[idx] = True
    return mask


def select_best_candidate_setup(candidates: List[Any], session_bucket: str = "", regime: str = "") -> Optional[Any]:
    """
    Choose best deterministic candidate setup for the RL-selected side using objective
    R:R, session suitability, and out-of-sample calibrated stats without altering SL bounds.
    """
    if not candidates:
        return None
    from core.strategy_catalogue import CATALOGUE_BY_ID

    def _score(cand: Any) -> Tuple[int, float, float]:
        meta = CATALOGUE_BY_ID.get(getattr(cand, "strategy_id", getattr(cand, "strategy_name", "")))
        sess_match = 1 if (meta and session_bucket in meta.allowed_sessions) else 0
        cal = float(getattr(cand, "calibrated_probability", 0.0) or 0.0)
        rr = float(getattr(cand, "risk_reward", 0.0) or 0.0)
        return (sess_match, cal, rr)

    return max(candidates, key=_score)


if TORCH_AVAILABLE:
    class QNetwork(nn.Module):
        """Compact CPU-friendly MLP estimating masked action values Q(s, a)."""

        def __init__(self, state_dim: int = OBSERVATION_DIM, action_dim: int = ACTION_COUNT, hidden_dim: int = 64):
            super().__init__()
            self.net = nn.Sequential(
                nn.Linear(state_dim, hidden_dim),
                nn.LayerNorm(hidden_dim),
                nn.ReLU(),
                nn.Linear(hidden_dim, hidden_dim),
                nn.ReLU(),
                nn.Linear(hidden_dim, action_dim),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.net(x)
else:
    class QNetwork:
        """Unavailable placeholder that keeps non-RL application imports safe."""

        def __init__(self, *args: Any, **kwargs: Any):
            _require_torch()


class ReplayBuffer:
    def __init__(self, capacity: int = 20_000, seed: int = 42):
        self.buffer: Deque[Tuple[np.ndarray, int, float, np.ndarray, bool, np.ndarray]] = deque(maxlen=capacity)
        self._rng = random.Random(seed)

    def push(
        self,
        state: np.ndarray,
        action: int,
        reward: float,
        next_state: np.ndarray,
        done: bool,
        next_legal_mask: np.ndarray,
    ):
        self.buffer.append(
            (
                np.asarray(state, dtype=np.float32),
                int(action),
                float(reward),
                np.asarray(next_state, dtype=np.float32),
                bool(done),
                np.asarray(next_legal_mask, dtype=bool),
            )
        )

    def sample(self, batch_size: int) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        _require_torch()
        batch = self._rng.sample(self.buffer, batch_size)
        states, actions, rewards, next_states, dones, masks = zip(*batch)
        return (
            torch.tensor(np.stack(states), dtype=torch.float32),
            torch.tensor(actions, dtype=torch.int64),
            torch.tensor(rewards, dtype=torch.float32),
            torch.tensor(np.stack(next_states), dtype=torch.float32),
            torch.tensor(dones, dtype=torch.float32),
            torch.tensor(np.stack(masks), dtype=torch.bool),
        )

    def __len__(self) -> int:
        return len(self.buffer)


class DoubleDQNPolicy:
    """
    Masked Double DQN policy operating strictly on CPU with small reproducible parameters.
    Legal action masking ensures risk guards and cash-equity constraints can never be bypassed.
    """

    algorithm_name = "DoubleDQN"

    def __init__(
        self,
        model_version: str = "rl_ddqn_v1.0.0",
        state_dim: int = OBSERVATION_DIM,
        hidden_dim: int = 64,
        gamma: float = 0.95,
        lr: float = 1e-3,
        seed: int = 42,
    ):
        _require_torch()
        self.model_version = model_version
        self.state_dim = state_dim
        self.hidden_dim = hidden_dim
        self.gamma = gamma
        self.lr = lr
        self.seed = seed

        torch.manual_seed(seed)
        self._py_rng = random.Random(seed)
        self.device = torch.device("cpu")

        self.online_net = QNetwork(state_dim=state_dim, action_dim=ACTION_COUNT, hidden_dim=hidden_dim).to(self.device)
        self.target_net = QNetwork(state_dim=state_dim, action_dim=ACTION_COUNT, hidden_dim=hidden_dim).to(self.device)
        self.target_net.load_state_dict(self.online_net.state_dict())
        self.target_net.eval()

        self.optimizer = optim.Adam(self.online_net.parameters(), lr=lr, weight_decay=1e-5)
        self.loss_fn = nn.SmoothL1Loss()
        self.replay = ReplayBuffer(capacity=25_000, seed=seed)
        self.train_steps = 0

    def q_values_for_state(self, state: np.ndarray) -> np.ndarray:
        self.online_net.eval()
        with torch.no_grad():
            t = torch.tensor(np.asarray(state, dtype=np.float32).reshape(1, -1), device=self.device)
            q = self.online_net(t).squeeze(0).cpu().numpy()
        return q

    def select_action(
        self,
        state: np.ndarray,
        legal_mask: np.ndarray,
        epsilon: float = 0.0,
        **_: Any,
    ) -> Tuple[int, Dict[str, float]]:
        legal_idxs = [i for i, ok in enumerate(legal_mask) if ok]
        if not legal_idxs:
            legal_idxs = [int(RLAction.NO_TRADE)]

        q_vals = self.q_values_for_state(state)
        q_dict = {ACTION_NAMES[i]: round(float(q_vals[i]), 4) for i in legal_idxs}

        if epsilon > 0.0 and self._py_rng.random() < epsilon:
            chosen = int(self._py_rng.choice(legal_idxs))
        else:
            best_idx = max(legal_idxs, key=lambda idx: float(q_vals[idx]))
            chosen = int(best_idx)
        return chosen, q_dict

    def optimize_step(self, batch_size: int = 64, target_sync_interval: int = 50) -> Optional[float]:
        if len(self.replay) < batch_size:
            return None
        self.online_net.train()
        states, actions, rewards, next_states, dones, next_masks = self.replay.sample(batch_size)

        q_all = self.online_net(states)
        q_sa = q_all.gather(1, actions.unsqueeze(1)).squeeze(1)

        with torch.no_grad():
            next_online_q = self.online_net(next_states).masked_fill(~next_masks, -1e9)
            best_next_actions = next_online_q.argmax(dim=1, keepdim=True)
            next_target_q = self.target_net(next_states).gather(1, best_next_actions).squeeze(1)
            target = rewards + self.gamma * (1.0 - dones) * next_target_q

        loss = self.loss_fn(q_sa, target)
        self.optimizer.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(self.online_net.parameters(), max_norm=5.0)
        self.optimizer.step()

        self.train_steps += 1
        if self.train_steps % max(1, target_sync_interval) == 0:
            self.target_net.load_state_dict(self.online_net.state_dict())

        return float(loss.item())

    def save(self, filepath: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        payload = {
            "model_version": self.model_version,
            "algorithm": self.algorithm_name,
            "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
            "state_dim": self.state_dim,
            "hidden_dim": self.hidden_dim,
            "gamma": self.gamma,
            "lr": self.lr,
            "seed": self.seed,
            "train_steps": self.train_steps,
            "online_state_dict": self.online_net.state_dict(),
            "target_state_dict": self.target_net.state_dict(),
        }
        torch.save(payload, filepath)
        return filepath

    @classmethod
    def load(cls, filepath: str) -> "DoubleDQNPolicy":
        _require_torch()
        payload = torch.load(filepath, map_location="cpu", weights_only=True)
        if payload.get("feature_schema_version") != OBSERVATION_SCHEMA_VERSION:
            raise ValueError(
                f"Incompatible RL schema version '{payload.get('feature_schema_version')}' "
                f"(expected '{OBSERVATION_SCHEMA_VERSION}')."
            )
        policy = cls(
            model_version=str(payload["model_version"]),
            state_dim=int(payload["state_dim"]),
            hidden_dim=int(payload.get("hidden_dim", 64)),
            gamma=float(payload.get("gamma", 0.95)),
            lr=float(payload.get("lr", 1e-3)),
            seed=int(payload.get("seed", 42)),
        )
        policy.online_net.load_state_dict(payload["online_state_dict"])
        policy.target_net.load_state_dict(payload["target_state_dict"])
        policy.train_steps = int(payload.get("train_steps", 0))
        policy.online_net.eval()
        policy.target_net.eval()
        return policy


class NoTradeBaselinePolicy:
    """Zero-risk baseline that always avoids new trades and exits immediately if ever holding."""

    model_version = "BASELINE_NO_TRADE"

    def select_action(self, state: np.ndarray, legal_mask: np.ndarray, **_: Any) -> Tuple[int, Dict[str, float]]:
        if legal_mask[int(RLAction.NO_TRADE)]:
            return int(RLAction.NO_TRADE), {"NO_TRADE": 0.0}
        if legal_mask[int(RLAction.EXIT)]:
            return int(RLAction.EXIT), {"EXIT": 0.0}
        legal = [i for i, ok in enumerate(legal_mask) if ok]
        act = legal[0] if legal else int(RLAction.NO_TRADE)
        return act, {ACTION_NAMES[act]: 0.0}


class RuleStrategyBaselinePolicy:
    """
    Deterministic rule-based comparison baseline using verified CORE_STRATEGY_VERSIONS
    inside the exact same historical RL environment & cost rules.
    """

    def __init__(self, mode: str = "CORE_SELECTOR"):
        # mode = "VWAP_EMA_PULLBACK" (single rule) or "CORE_SELECTOR" (all verified strategies)
        self.mode = mode
        self.model_version = f"BASELINE_{mode}"

    def select_action(
        self,
        state: np.ndarray,
        legal_mask: np.ndarray,
        context_env: Optional[Dict[str, Any]] = None,
        **_: Any,
    ) -> Tuple[int, Dict[str, float]]:
        if legal_mask[int(RLAction.HOLD)] or legal_mask[int(RLAction.EXIT)]:
            if legal_mask[int(RLAction.HOLD)]:
                return int(RLAction.HOLD), {"HOLD": 1.0}
            return int(RLAction.EXIT), {"EXIT": 1.0}

        if not context_env:
            return int(RLAction.NO_TRADE), {"NO_TRADE": 0.0}

        if self.mode == "CATALOGUE_SELECTOR":
            cands = context_env.get("candidates") or {}
            long_c = list(cands.get("long_candidates", []) or [])
            short_c = list(cands.get("short_candidates", []) or [])
            if long_c and not short_c and legal_mask[int(RLAction.LONG)]:
                return int(RLAction.LONG), {"LONG": 1.0}
            if short_c and not long_c and legal_mask[int(RLAction.SHORT)]:
                return int(RLAction.SHORT), {"SHORT": 1.0}
            if long_c and short_c:
                best_l = float(getattr(long_c[0], "risk_reward", 0.0) or 0.0)
                best_s = float(getattr(short_c[0], "risk_reward", 0.0) or 0.0)
                if best_l > best_s and legal_mask[int(RLAction.LONG)]:
                    return int(RLAction.LONG), {"LONG": 1.0}
                if best_s > best_l and legal_mask[int(RLAction.SHORT)]:
                    return int(RLAction.SHORT), {"SHORT": 1.0}
            return int(RLAction.NO_TRADE), {"NO_TRADE": 0.0}

        strategies: Sequence[str] = (
            ("VWAP_EMA_PULLBACK",) if self.mode == "VWAP_EMA_PULLBACK" else tuple(CORE_STRATEGY_VERSIONS.keys())
        )
        chosen_dir: Optional[str] = None
        dirs_seen = set()
        for s_name in strategies:
            cand = evaluate_raw_strategy_at_bar(
                strategy_name=s_name,
                df=context_env["df"],
                bar_idx=context_env["bar_idx"],
                vwap=context_env["vwap"],
                ema9=context_env["ema9"],
                ema21=context_env["ema21"],
                rsi=context_env["rsi"],
                atr=context_env["atr"],
                st_dir=context_env["st_dir"],
                st_line=context_env["st_line"],
                avg_vol=context_env["avg_vol"],
            )
            d = cand.get("direction")
            if d in ("LONG", "SHORT"):
                dirs_seen.add(d)
                if chosen_dir is None:
                    chosen_dir = d

        if len(dirs_seen) > 1 or chosen_dir is None:
            return int(RLAction.NO_TRADE), {"NO_TRADE": 0.0}

        act = int(RLAction.LONG) if chosen_dir == "LONG" else int(RLAction.SHORT)
        if legal_mask[act]:
            return act, {ACTION_NAMES[act]: 1.0}
        return int(RLAction.NO_TRADE), {"NO_TRADE": 0.0}
