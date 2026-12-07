"""
tests/conftest.py — Isolate pytest runs from mutating workspace data_store/nse_assistant.db.
"""

import os
import shutil
import sys
import tempfile

_TEST_DB_DIR = tempfile.mkdtemp(prefix="dhanvix_pytest_")
os.environ["DB_PATH"] = os.path.join(_TEST_DB_DIR, "pytest_dhanvix.db")
os.environ.pop("DATABASE_URL", None)


def pytest_sessionfinish(session, exitstatus):
    try:
        ws = sys.modules.get("web_server")
        if ws is not None and getattr(ws, "ORCH", None) is not None:
            try:
                ws.ORCH.stop_market_data_refresh_loop()
                ws.ORCH.running = False
                ws.ORCH.storage.conn.close()
            except Exception:
                pass
    finally:
        shutil.rmtree(_TEST_DB_DIR, ignore_errors=True)
