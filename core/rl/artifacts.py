"""
core/rl/artifacts.py — Persistent RL Model Artifact Store.

Ensures trained RL candidate and active models survive container restarts and are
accessible across decoupled cloud containers (rl-worker, api, worker) via:
  1. Database blob + metadata persistence in `rl_model_artifacts` (primary cross-container source)
  2. Local/shared filesystem artifact cache under `RL_ARTIFACT_DIR` with SHA-256 verification
"""

from __future__ import annotations

import hashlib
import os
from typing import Any, Dict, Optional

from core.storage import AssistantStorage, now_ist_str


def resolve_artifact_dir(configured_dir: Optional[str] = None) -> str:
    base = (
        configured_dir
        or os.environ.get("RL_ARTIFACT_DIR")
        or os.path.join("data_store", "rl_models")
    )
    os.makedirs(base, exist_ok=True)
    return base


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class RLArtifactStore:
    """Manages saving, verifying, and loading RL model checkpoints across containers."""

    def __init__(self, storage: AssistantStorage, artifact_dir: Optional[str] = None):
        self.storage = storage
        self.artifact_dir = resolve_artifact_dir(artifact_dir)

    def artifact_path_for(self, model_version: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in str(model_version))
        return os.path.join(self.artifact_dir, f"{safe}.pt")

    def save_checkpoint_bytes(
        self,
        model_version: str,
        raw_bytes: bytes,
        algorithm: str = "DoubleDQN",
        schema_version: str = "2.0.0",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        checksum = compute_sha256(raw_bytes)
        path = self.artifact_path_for(model_version)
        os.makedirs(os.path.dirname(path) or self.artifact_dir, exist_ok=True)
        with open(path, "wb") as f:
            f.write(raw_bytes)

        meta = dict(metadata or {})
        meta["checksum_sha256"] = checksum
        meta["byte_size"] = len(raw_bytes)
        meta["saved_ist"] = now_ist_str()

        if hasattr(self.storage, "save_rl_model_artifact"):
            self.storage.save_rl_model_artifact(
                model_version=model_version,
                algorithm=algorithm,
                schema_version=schema_version,
                artifact_path=path,
                checksum_sha256=checksum,
                weights_blob=raw_bytes,
                metadata=meta,
            )
        return {
            "model_version": model_version,
            "artifact_path": path,
            "checksum_sha256": checksum,
            "byte_size": len(raw_bytes),
        }

    def materialize_checkpoint(self, model_version: str, preferred_path: Optional[str] = None) -> Optional[str]:
        """
        Ensure a local file exists and passes SHA-256 check if artifact record exists in DB.
        Hydrates from DB blob if local disk file is absent (e.g. fresh ephemeral container).
        """
        rec = self.storage.get_rl_model_artifact(model_version) if hasattr(self.storage, "get_rl_model_artifact") else None
        expected_hash = (rec or {}).get("checksum_sha256")
        candidates = [p for p in (preferred_path, (rec or {}).get("artifact_path"), self.artifact_path_for(model_version)) if p]

        for p in candidates:
            if os.path.exists(p):
                if not expected_hash:
                    return p
                try:
                    with open(p, "rb") as f:
                        actual = compute_sha256(f.read())
                    if actual == expected_hash:
                        return p
                except Exception:
                    pass

        blob = (rec or {}).get("weights_blob")
        if blob:
            raw_bytes = bytes(blob)
            if expected_hash and compute_sha256(raw_bytes) != expected_hash:
                return None
            target_path = preferred_path or (rec or {}).get("artifact_path") or self.artifact_path_for(model_version)
            os.makedirs(os.path.dirname(target_path) or self.artifact_dir, exist_ok=True)
            with open(target_path, "wb") as f:
                f.write(raw_bytes)
            return target_path
        return None
