"""Regression tests for running the DHANVIX web runtime without optional PyTorch."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def test_rl_package_imports_without_torch() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    script = r'''
import builtins

real_import = builtins.__import__

def block_torch(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "torch" or name.startswith("torch."):
        raise ModuleNotFoundError("No module named 'torch'")
    return real_import(name, globals, locals, fromlist, level)

builtins.__import__ = block_torch

import core.rl
import engine.orchestrator  # The Render web-server startup import path.
import rl_worker  # The dedicated worker must also import without optional PyTorch.
from core.rl.policy import (
    TORCH_AVAILABLE,
    DoubleDQNPolicy,
    NoTradeBaselinePolicy,
    RLAction,
    legal_action_mask,
)
from core.rl.shadow import RLShadowEngine
from core.rl.trainer import train_and_evaluate_rl_candidate

assert TORCH_AVAILABLE is False
assert RLShadowEngine(object()).runtime_status["runtime_dependency_status"] == "UNAVAILABLE_DEPENDENCY"
mask = legal_action_mask(has_position=False, can_open_trade=False)
action, _ = NoTradeBaselinePolicy().select_action([], mask)
assert action == int(RLAction.NO_TRADE)

try:
    DoubleDQNPolicy()
except RuntimeError as exc:
    assert "optional dependency" in str(exc).lower()
else:
    raise AssertionError("DoubleDQNPolicy must fail clearly when PyTorch is unavailable")

try:
    train_and_evaluate_rl_candidate()
except RuntimeError as exc:
    assert "optional PyTorch dependency" in str(exc)
else:
    raise AssertionError("RL training must fail clearly when PyTorch is unavailable")

print("OPTIONAL_TORCH_IMPORT: PASS")
'''
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(repo_root) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )

    assert result.returncode == 0, (
        f"Optional-PyTorch subprocess failed (exit {result.returncode}).\n"
        f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert "OPTIONAL_TORCH_IMPORT: PASS" in result.stdout
