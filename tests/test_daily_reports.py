from pathlib import Path
from fastapi.testclient import TestClient

import web_server
from core.daily_report import collect_daily_report_snapshot, generate_and_store_daily_report
from core.jobs import JobType, MarketSchedulePlanner
from core.storage import AssistantStorage


def test_daily_report_generation_duplicate_prevention_and_pdf_download(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "reports.db"))
    monkeypatch.setattr(web_server.ORCH, "storage", storage)
    monkeypatch.setattr("core.daily_report.DATA_DIR", tmp_path)

    # Track a learning-to-implementation record
    storage.upsert_ai_learning({
        "learning_id": "lrn_001",
        "discovery_date": "2026-12-13",
        "title": "EMA 20/200 Volume Filter",
        "description": "Require >= 1.2x relative volume on EMA crossover.",
        "status": "IMPLEMENTED",
        "related_module": "agents/ma_phase_agent.py",
        "implementation_date": "2026-12-13",
        "validation_status": "VALIDATED",
    })

    # Verify snapshot cleanly separates paper trading from RL training & does not fabricate improvement
    snap = collect_daily_report_snapshot(storage, report_date="2026-12-13", trigger_mode="MANUAL")
    assert snap["rl_training"]["summary_statement"] == "NO NEW MODEL TRAINING TODAY."
    assert snap["model_comparison"]["status"] == "INSUFFICIENT_EVIDENCE"
    assert len(snap["learning_tracker"]["implemented_today"]) == 1

    # Generate PDF & check duplicate prevention when force=False
    rep1 = generate_and_store_daily_report(storage, report_date="2026-12-13", trigger_mode="SCHEDULED", force=False)
    assert rep1["status"] == "COMPLETED"
    assert Path(rep1["pdf_path"]).exists()
    rep2 = generate_and_store_daily_report(storage, report_date="2026-12-13", trigger_mode="SCHEDULED", force=False)
    assert rep2["generated_ist"] == rep1["generated_ist"]

    # API list + PDF download + preview
    client = TestClient(web_server.app)
    lst = client.get("/api/daily-reports")
    assert lst.status_code == 200
    assert len(lst.json()["reports"]) == 1

    dl = client.get("/api/daily-reports/2026-12-13/pdf?download=true")
    assert dl.status_code == 200
    assert dl.headers["content-type"] == "application/pdf"
    assert dl.content.startswith(b"%PDF")

    # Verify scheduler enqueues DAILY_AI_REPORT at 17:05 IST on trading day
    import datetime
    from core.storage import IST
    planner = MarketSchedulePlanner(storage)
    due = planner.compute_due_jobs(datetime.datetime(2026, 12, 11, 17, 5, tzinfo=IST))
    assert any(j["job_type"] == JobType.DAILY_AI_REPORT for j in due)
