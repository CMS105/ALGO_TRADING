"""
agents/base.py — Shared BaseAgent ensuring every agent maintains:
1. Its own dedicated rotating log file (`logs/<agent_name>.log`)
2. Persistence to SQLite `agent_logs`
3. Clamped confidence score (0-100) and structured rationale
"""

import os
from typing import Any, Dict, List, Optional
from loguru import logger

from config import LOG_DIR
from core.models import AgentResult
from core.storage import AssistantStorage, now_ist_str

_CONFIGURED_SINKS: set[str] = set()


class BaseAgent:
    agent_name: str = "base_agent"

    def __init__(self, storage: Optional[AssistantStorage] = None):
        self.storage = storage
        self.log_path = os.path.join(LOG_DIR, f"{self.agent_name}.log")
        if self.agent_name not in _CONFIGURED_SINKS:
            target = self.agent_name
            logger.add(
                self.log_path,
                rotation="1 day",
                retention="7 days",
                level="INFO",
                filter=lambda rec, t=target: rec["extra"].get("agent") == t,
                format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {message}",
            )
            _CONFIGURED_SINKS.add(self.agent_name)
        self.log = logger.bind(agent=self.agent_name)

    def build_result(
        self,
        symbol: str,
        confidence: int,
        bias: str,
        summary: str,
        reasons: Optional[List[str]] = None,
        data: Optional[Dict[str, Any]] = None,
        persist_log: bool = True,
    ) -> AgentResult:
        clamped = max(0, min(100, int(round(confidence))))
        res = AgentResult(
            agent_name=self.agent_name,
            symbol=symbol.upper() if symbol else "MARKET",
            confidence=clamped,
            bias=bias,
            summary=summary,
            reasons=reasons or [],
            data=data or {},
            timestamp_ist=now_ist_str(),
        )
        self.log.info(f"[{res.symbol}] bias={res.bias} conf={res.confidence} | {res.summary}")
        if persist_log and self.storage:
            self.storage.log_agent_run(res.to_dict())
        return res
