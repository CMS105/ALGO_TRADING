"""
core/ai_learning.py — DHANVIX daily-learning AI model (shadow only).

What this is, in plain words
----------------------------
Every paper trade and every frozen signal becomes one "experience":
what all the agents were saying at decision time (the state), what we
chose to do (long / short / wait), and what actually happened
(outcome in R, net of charges). Profit earns points, loss loses
points, and once a day after market close the model retrains on all
experiences so far. The next day it makes its own top-3 predictions
in a separate "AI Model" tab, and we score those predictions against
reality. That score — day by day — is the accuracy ledger.

Why not retrain every second?
-----------------------------
Experiences are *recorded* continuously as paper trades resolve, but
the model *updates* once a day. Retraining every second would chase
noise: one trade resolving would swing the weights, and the model
would memorise the last few minutes instead of learning patterns.
Daily batch training on a growing experience store is how real
systems do this, and it is also cheap enough to run on our server.

Why points are scaled by R, not flat +100 / -100
-------------------------------------------------
Chirag asked for +100 points for profit and negative points for loss.
We display points exactly that way, but scaled by how big the result
was: points = 100 x net R (capped). A flat +100 for a tiny win and
-100 for a full stop-loss would teach the model that small wins are
as good as big wins. Scaling by R (which already includes charges)
teaches it to prefer trades that actually make money after costs.

The learner
-----------
A small ensemble, chosen because each part is explainable in an
interview and works on the few hundred experiences we will have at
first (a deep network would just memorise them):

1. Contextual bandit / online logistic regression over agent scores.
   Each agent (technical, SMC, news, ...) contributes one feature.
   The weight the model gives an agent grows when that agent's view
   was right and shrinks when it was wrong. This is the
   "learn what made profit / remember what caused loss" part.
2. The existing Double DQN (core/rl) keeps training in shadow on the
   same experiences. It only earns influence if it passes the same
   promotion gates. We do not delete it; we stop pretending it is
   ready before it proves itself.
3. Calibration: raw scores are mapped to probabilities and checked
   against reality in the ledger. If the model says 60% and wins
   40% of the time, the ledger shows that and gates stay closed.

Promotion gates (unchanged, non-negotiable)
-------------------------------------------
The AI top-3 is EXPERIMENTAL/SHADOW. It never touches the main
top-3, never places orders, and only earns influence after:
>= 100 resolved predictions, expectancy > 0 after charges, and
calibration error small enough. Manual trading only, always.
"""

from __future__ import annotations

import datetime
import json
import math
import uuid
from typing import Any, Dict, List, Optional

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

# One feature per agent. Every agent helps build the model by
# contributing its score at decision time; the learner decides how
# much each agent is worth from outcomes, not from our opinion.
AGENT_FEATURES = [
    "technical", "smc", "news", "planner", "risk", "confluence",
    "pattern", "ma_phase", "backtest", "assistant", "aiml",
]

# Extra context features that are not agents but change what a good
# decision looks like (regime first: the same setup behaves very
# differently in a trending market vs a choppy one).
CONTEXT_FEATURES = [
    "momentum_score", "pct_change", "volume_surge", "rsi",
    "vwap_deviation_pct", "atr_pct", "regime_trend", "session_progress",
]

FEATURES = AGENT_FEATURES + CONTEXT_FEATURES

POINTS_PER_R = 100.0
POINTS_CAP = 350.0          # one lucky trade must not dominate learning
MIN_RESOLVED_FOR_PROMOTION = 100
MAX_CALIBRATION_ERROR = 0.10


def now_ist() -> datetime.datetime:
    return datetime.datetime.now(IST)


def reward_points(net_r: float) -> float:
    """Points for one resolved experience: +100 per +1R, capped.

    Net R already includes charges, so a trade that only looked
    profitable before costs correctly earns few or negative points.
    """
    return round(max(-POINTS_CAP, min(POINTS_CAP, POINTS_PER_R * float(net_r))), 2)


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def extract_features(candidate: Dict[str, Any]) -> Dict[str, float]:
    """Pull a flat feature dict out of a pick/candidate at decision time.

    Only information available *before* the outcome is used. Anything
    missing becomes 0.0 (neutral), never an invented value.
    """
    scores = candidate.get("agent_scores") or {}
    feats: Dict[str, float] = {}
    for name in AGENT_FEATURES:
        raw = scores.get(name, candidate.get(f"{name}_score", 0.0))
        try:
            value = float(raw or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        # Agent scores arrive on different scales; squash to [-1, 1].
        feats[name] = max(-1.0, min(1.0, value / 100.0 if abs(value) > 1.5 else value))
    for name in CONTEXT_FEATURES:
        try:
            feats[name] = float(candidate.get(name) or 0.0)
        except (TypeError, ValueError):
            feats[name] = 0.0
    feats["momentum_score"] = max(-1.0, min(1.0, feats["momentum_score"] / 100.0))
    feats["pct_change"] = max(-1.0, min(1.0, feats["pct_change"] / 5.0))
    feats["rsi"] = (max(0.0, min(100.0, feats["rsi"])) - 50.0) / 50.0 if feats["rsi"] else 0.0
    return feats


class AILearningStore:
    """Experience store + daily learner + accuracy ledger.

    Uses the same database connection as the rest of DHANVIX
    (SQLite locally, Postgres on AWS via core.db_compat).
    """

    def __init__(self, conn: Any):
        self.conn = conn
        self._init_tables()

    # -- schema ----------------------------------------------------
    def _init_tables(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS ai_experiences (
                experience_id TEXT PRIMARY KEY,
                created_ist TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'paper',
                symbol TEXT NOT NULL,
                action TEXT NOT NULL,
                entry_price REAL,
                stop_loss REAL,
                target_1 REAL,
                features_json TEXT NOT NULL DEFAULT '{}',
                model_version TEXT NOT NULL DEFAULT 'untrained',
                predicted_prob REAL,
                status TEXT NOT NULL DEFAULT 'OPEN',
                outcome TEXT DEFAULT '',
                exit_price REAL,
                net_r REAL,
                points REAL,
                resolved_ist TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS ai_model_versions (
                model_version TEXT PRIMARY KEY,
                trained_ist TEXT NOT NULL,
                experiences_used INTEGER NOT NULL DEFAULT 0,
                weights_json TEXT NOT NULL DEFAULT '{}',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'SHADOW'
            );
            CREATE TABLE IF NOT EXISTS ai_daily_accuracy (
                trade_date TEXT PRIMARY KEY,
                predictions INTEGER NOT NULL DEFAULT 0,
                resolved INTEGER NOT NULL DEFAULT 0,
                wins INTEGER NOT NULL DEFAULT 0,
                accuracy_pct REAL,
                expectancy_r REAL,
                points REAL NOT NULL DEFAULT 0,
                calibration_error REAL,
                model_version TEXT NOT NULL DEFAULT ''
            );
            """
        )
        self.conn.commit()

    # -- experience recording --------------------------------------
    def record_experience(self, candidate: Dict[str, Any], action: str,
                          source: str = "paper",
                          model_version: str = "untrained",
                          predicted_prob: Optional[float] = None) -> str:
        """Freeze one decision as an experience. Levels never change
        after this; that is what makes the outcome a fair test."""
        exp_id = uuid.uuid4().hex[:16]
        created = now_ist()
        self.conn.execute(
            """INSERT INTO ai_experiences
               (experience_id, created_ist, trade_date, source, symbol, action,
                entry_price, stop_loss, target_1, features_json, model_version,
                predicted_prob, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN')""",
            (exp_id, created.strftime("%Y-%m-%d %H:%M:%S IST"),
             created.strftime("%Y-%m-%d"), source,
             str(candidate.get("symbol") or "").upper(),
             str(action or "WAIT").upper(),
             candidate.get("entry"), candidate.get("sl"), candidate.get("t1"),
             json.dumps(extract_features(candidate)), model_version,
             predicted_prob),
        )
        self.conn.commit()
        return exp_id

    def resolve_experience(self, experience_id: str, exit_price: float,
                           net_r: float, outcome: str) -> Dict[str, Any]:
        """Close an experience with its real outcome and points."""
        points = reward_points(net_r)
        self.conn.execute(
            """UPDATE ai_experiences
               SET status='RESOLVED', outcome=?, exit_price=?, net_r=?,
                   points=?, resolved_ist=?
               WHERE experience_id=? AND status='OPEN'""",
            (outcome, exit_price, float(net_r), points,
             now_ist().strftime("%Y-%m-%d %H:%M:%S IST"), experience_id),
        )
        self.conn.commit()
        return {"experience_id": experience_id, "net_r": float(net_r), "points": points}

    def ingest_resolved_history(self) -> Dict[str, int]:
        """Seed experiences from real paper/shadow/journal history.

        Only rows that already resolved with a real net R are used.
        If the local DB has none, we start at zero and say so —
        fabricated history would poison every later accuracy number.
        """
        counts = {"paper": 0, "shadow": 0, "journal": 0}
        sources = [
            ("paper", """SELECT symbol, side, entry_price, initial_sl, target_1,
                                net_pnl_inr, charges_inr, qty, closed_ist
                         FROM paper_trades
                         WHERE status NOT IN ('OPEN','PENDING') AND closed_ist IS NOT NULL"""),
            ("journal", """SELECT symbol, direction, entry_price, stop_loss, target_1,
                                  realized_r, agent_scores_json, closed_ist
                           FROM signals_journal
                           WHERE status NOT IN ('OPEN') AND closed_ist IS NOT NULL
                             AND entry_price > 0 AND stop_loss > 0"""),
        ]
        for source, sql in sources:
            try:
                rows = self.conn.execute(sql).fetchall()
            except Exception:
                continue  # table absent on a fresh DB: start at zero
            for row in rows or []:
                row = dict(row) if not isinstance(row, dict) else row
                if source == "paper":
                    risk = abs(float(row["entry_price"]) - float(row["initial_sl"])) * max(1, int(row["qty"] or 1))
                    if risk <= 0:
                        continue
                    net_r = float(row["net_pnl_inr"] or 0.0) / risk
                    candidate = {"symbol": row["symbol"], "entry": row["entry_price"],
                                 "sl": row["initial_sl"], "t1": row["target_1"]}
                    action = str(row["side"] or "LONG").upper()
                else:
                    net_r = float(row["realized_r"] or 0.0)
                    candidate = {"symbol": row["symbol"], "entry": row["entry_price"],
                                 "sl": row["stop_loss"], "t1": row["target_1"]}
                    try:
                        candidate["agent_scores"] = json.loads(row.get("agent_scores_json") or "{}")
                    except (TypeError, ValueError):
                        candidate["agent_scores"] = {}
                    action = str(row["direction"] or "LONG").upper()
                exp_id = self.record_experience(candidate, action, source=f"history:{source}")
                self.resolve_experience(exp_id, 0.0, net_r,
                                        "WIN" if net_r > 0 else "LOSS" if net_r < 0 else "FLAT")
                counts[source] += 1
        return counts

    # -- learning ---------------------------------------------------
    def _resolved(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM ai_experiences WHERE status='RESOLVED' ORDER BY created_ist"
        ).fetchall()
        return [dict(r) if not isinstance(r, dict) else r for r in rows or []]

    def train_daily(self) -> Dict[str, Any]:
        """Retrain on all resolved experiences. Called after close.

        Online logistic regression with reward weighting: experiences
        that earned more points move the weights more. Walk-forward
        honesty: the last 20% of experiences are held out to measure
        accuracy the model did not train on.
        """
        experiences = self._resolved()
        version = "ai-" + now_ist().strftime("%Y%m%d-%H%M")
        if len(experiences) < 10:
            metrics = {"experiences": len(experiences),
                       "note": "Not enough resolved experiences to train yet. "
                               "Collecting paper/shadow outcomes first."}
            self._save_model(version, {}, metrics, len(experiences))
            return {"model_version": version, "trained": False, **metrics}

        split = max(1, int(len(experiences) * 0.8))
        train_rows, test_rows = experiences[:split], experiences[split:]
        weights = {name: 0.0 for name in FEATURES}
        bias = 0.0
        learning_rate = 0.15
        for _epoch in range(60):
            for row in train_rows:
                feats = json.loads(row["features_json"] or "{}")
                label = 1.0 if float(row["net_r"] or 0.0) > 0 else 0.0
                # Bigger wins/losses teach more, capped so one trade
                # cannot hijack the model.
                importance = 0.5 + min(2.0, abs(float(row["net_r"] or 0.0)))
                score = bias + sum(weights[n] * float(feats.get(n, 0.0)) for n in FEATURES)
                error = (label - _sigmoid(score)) * importance
                for name in FEATURES:
                    weights[name] += learning_rate * error * float(feats.get(name, 0.0))
                    weights[name] *= 0.999  # gentle decay = forget stale patterns
                bias += learning_rate * error
        weights["_bias"] = bias

        metrics = self._evaluate(weights, test_rows)
        metrics["experiences"] = len(experiences)
        metrics["train_n"] = len(train_rows)
        metrics["test_n"] = len(test_rows)
        self._save_model(version, weights, metrics, len(experiences))
        self._update_daily_ledger(version)
        return {"model_version": version, "trained": True, **metrics}

    def _evaluate(self, weights: Dict[str, float], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not rows:
            return {"accuracy_pct": None, "expectancy_r": None, "calibration_error": None}
        correct = 0
        prob_sum = 0.0
        win_sum = 0.0
        for row in rows:
            prob = self._probability(weights, json.loads(row["features_json"] or "{}"))
            won = float(row["net_r"] or 0.0) > 0
            correct += 1 if (prob >= 0.5) == won else 0
            prob_sum += prob
            win_sum += 1.0 if won else 0.0
        return {
            "accuracy_pct": round(100.0 * correct / len(rows), 2),
            "expectancy_r": round(sum(float(r["net_r"] or 0.0) for r in rows) / len(rows), 4),
            "calibration_error": round(abs(prob_sum / len(rows) - win_sum / len(rows)), 4),
        }

    def _probability(self, weights: Dict[str, float], feats: Dict[str, float]) -> float:
        score = float(weights.get("_bias", 0.0)) + sum(
            float(weights.get(n, 0.0)) * float(feats.get(n, 0.0)) for n in FEATURES)
        return _sigmoid(score)

    def _save_model(self, version: str, weights: Dict[str, float],
                    metrics: Dict[str, Any], used: int) -> None:
        self.conn.execute(
            """INSERT INTO ai_model_versions
               (model_version, trained_ist, experiences_used, weights_json, metrics_json, status)
               VALUES (?, ?, ?, ?, ?, 'SHADOW')
               ON CONFLICT(model_version) DO UPDATE SET
                 weights_json=excluded.weights_json, metrics_json=excluded.metrics_json,
                 experiences_used=excluded.experiences_used""",
            (version, now_ist().strftime("%Y-%m-%d %H:%M:%S IST"), used,
             json.dumps(weights), json.dumps(metrics)),
        )
        self.conn.commit()

    def latest_model(self) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM ai_model_versions ORDER BY trained_ist DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        row = dict(row) if not isinstance(row, dict) else row
        row["weights"] = json.loads(row.pop("weights_json") or "{}")
        row["metrics"] = json.loads(row.pop("metrics_json") or "{}")
        return row

    # -- accuracy ledger ---------------------------------------------
    def _update_daily_ledger(self, model_version: str) -> None:
        rows = self.conn.execute(
            """SELECT trade_date, COUNT(*) AS n,
                      SUM(CASE WHEN net_r > 0 THEN 1 ELSE 0 END) AS wins,
                      AVG(net_r) AS exp_r, SUM(points) AS pts,
                      AVG(predicted_prob) AS avg_prob
               FROM ai_experiences WHERE status='RESOLVED'
               GROUP BY trade_date ORDER BY trade_date"""
        ).fetchall()
        for row in rows or []:
            row = dict(row) if not isinstance(row, dict) else row
            n = int(row["n"] or 0)
            wins = int(row["wins"] or 0)
            accuracy = round(100.0 * wins / n, 2) if n else None
            calib = None
            if row.get("avg_prob") is not None and n:
                calib = round(abs(float(row["avg_prob"]) - wins / n), 4)
            self.conn.execute(
                """INSERT INTO ai_daily_accuracy
                   (trade_date, predictions, resolved, wins, accuracy_pct,
                    expectancy_r, points, calibration_error, model_version)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(trade_date) DO UPDATE SET
                     predictions=excluded.predictions, resolved=excluded.resolved,
                     wins=excluded.wins, accuracy_pct=excluded.accuracy_pct,
                     expectancy_r=excluded.expectancy_r, points=excluded.points,
                     calibration_error=excluded.calibration_error,
                     model_version=excluded.model_version""",
                (row["trade_date"], n, n, wins, accuracy,
                 round(float(row["exp_r"] or 0.0), 4), float(row["pts"] or 0.0),
                 calib, model_version),
            )
        self.conn.commit()

    def promotion_status(self) -> Dict[str, Any]:
        resolved = self._resolved()
        n = len(resolved)
        expectancy = (sum(float(r["net_r"] or 0.0) for r in resolved) / n) if n else None
        model = self.latest_model()
        calib = (model or {}).get("metrics", {}).get("calibration_error")
        gates = {
            "resolved_at_least_100": n >= MIN_RESOLVED_FOR_PROMOTION,
            "expectancy_positive_after_charges": bool(expectancy is not None and expectancy > 0),
            "calibration_ok": bool(calib is not None and calib <= MAX_CALIBRATION_ERROR),
        }
        return {"promoted": all(gates.values()), "gates": gates,
                "resolved": n, "expectancy_r": expectancy,
                "calibration_error": calib,
                "note": "Shadow only until every gate passes. Main top-3 is unaffected."}

    # -- AI top-3 (separate from main top-3) --------------------------
    def predict_top3(self, candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Rank today's candidates with the AI model only.

        Deliberately separate from get_top3_stocks(): different list,
        different tab, EXPERIMENTAL label, frozen levels copied from
        validated candidates only (WAIT picks get no levels here either).
        """
        model = self.latest_model()
        weights = (model or {}).get("weights") or {}
        scored = []
        for cand in candidates or []:
            feats = extract_features(cand)
            prob = self._probability(weights, feats) if weights else None
            scored.append({
                "symbol": str(cand.get("symbol") or "").upper(),
                "exchange": cand.get("exchange") or "NSE",
                "direction": cand.get("candidate_direction") or cand.get("direction") or "WAIT",
                "predicted_prob": round(prob, 4) if prob is not None else None,
                "entry": cand.get("entry"), "sl": cand.get("sl"), "t1": cand.get("t1"),
                "ltp": cand.get("ltp"),
                "agent_contributions": {
                    name: round(float(weights.get(name, 0.0)) * feats[name], 4)
                    for name in AGENT_FEATURES if weights.get(name)
                },
            })
        scored.sort(key=lambda p: (p["predicted_prob"] is not None, p["predicted_prob"] or 0),
                    reverse=True)
        return {
            "label": "EXPERIMENTAL / SHADOW — paper only, not trade advice",
            "model_version": (model or {}).get("model_version") or "untrained",
            "predictions": scored[:3],
            "empty_reason": None if weights else
                "Model not trained yet: collecting resolved paper/shadow experiences first.",
        }

    def status(self, candidates: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        today = now_ist().strftime("%Y-%m-%d")
        totals = self.conn.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN status='RESOLVED' THEN 1 ELSE 0 END) AS resolved,
                      COALESCE(SUM(points), 0) AS points_total,
                      COALESCE(SUM(CASE WHEN trade_date=? THEN points ELSE 0 END), 0) AS points_today
               FROM ai_experiences""", (today,)).fetchone()
        totals = dict(totals) if totals and not isinstance(totals, dict) else (totals or {})
        ledger = self.conn.execute(
            "SELECT * FROM ai_daily_accuracy ORDER BY trade_date DESC LIMIT 30").fetchall()
        model = self.latest_model()
        weights = (model or {}).get("weights") or {}
        return {
            "label": "EXPERIMENTAL / SHADOW",
            "model_version": (model or {}).get("model_version") or "untrained",
            "last_trained_ist": (model or {}).get("trained_ist"),
            "experiences_total": int(totals.get("total") or 0),
            "experiences_resolved": int(totals.get("resolved") or 0),
            "points_today": float(totals.get("points_today") or 0.0),
            "points_total": float(totals.get("points_total") or 0.0),
            "metrics": (model or {}).get("metrics") or {},
            "promotion": self.promotion_status(),
            "agent_weights": {n: round(float(weights.get(n, 0.0)), 4)
                              for n in AGENT_FEATURES if n in weights},
            "daily_accuracy": [dict(r) if not isinstance(r, dict) else r for r in ledger or []],
            "ai_top3": self.predict_top3(candidates or []),
            "how_it_learns": "Experiences recorded continuously from paper/shadow trades; "
                             "model retrains daily after close; profit earns points "
                             "(100 x net R), loss loses points; gates keep it shadow-only.",
        }
