"""
core/system_metrics.py — Lightweight cloud resource & process health telemetry
for DHANVIX API, Worker, Scheduler, and RL Worker heartbeats.
"""

from __future__ import annotations

import os
import shutil
import time
from typing import Any, Dict

from config import DATA_DIR

_PROCESS_START_EPOCH = time.time()


def get_process_rss_mb() -> float | None:
    """Return current process resident set size (RSS) in MB without requiring psutil."""
    # Linux /proc/self/status
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return round(float(parts[1]) / 1024.0, 2)
    except Exception:
        pass

    # Optional psutil fallback (Windows / macOS / containers)
    try:
        import psutil  # type: ignore

        rss = psutil.Process(os.getpid()).memory_info().rss
        return round(float(rss) / (1024.0 * 1024.0), 2)
    except Exception:
        pass

    # POSIX resource fallback
    try:
        import resource  # type: ignore

        ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KB; macOS reports bytes
        mb = float(ru) / (1024.0 * 1024.0) if os.uname().sysname == "Darwin" else float(ru) / 1024.0
        return round(mb, 2)
    except Exception:
        return None


def get_cloud_resource_metrics() -> Dict[str, Any]:
    """Collect process memory, uptime, load average, and data_store disk headroom."""
    disk_free_gb = None
    try:
        usage = shutil.disk_usage(DATA_DIR)
        disk_free_gb = round(usage.free / (1024.0 ** 3), 2)
    except Exception:
        pass

    load_1m = None
    try:
        load_1m = round(os.getloadavg()[0], 2)
    except Exception:
        pass

    return {
        "pid": os.getpid(),
        "uptime_sec": round(max(0.0, time.time() - _PROCESS_START_EPOCH), 1),
        "rss_mb": get_process_rss_mb(),
        "disk_free_gb": disk_free_gb,
        "load_1m": load_1m,
    }
