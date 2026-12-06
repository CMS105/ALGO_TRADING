"""
core/storage.py — SQLite persistence for deduplicated news, agent logs, watchlists,
signals/journal, paper trades, strategy scoreboard, and multi-month 5m candle cache.
"""

import json
import os
import sqlite3
import threading
import datetime
from typing import Any, Dict, List, Optional


IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def now_ist_str() -> str:
    return datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")


class AssistantStorage:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_tables()

    def _init_tables(self):
        with self.lock:
            cur = self.conn.cursor()
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS news_items (
                    uid TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    link TEXT,
                    published_ist TEXT,
                    ts_epoch REAL,
                    tickers_json TEXT,
                    event_type TEXT,
                    sentiment TEXT,
                    strength INTEGER,
                    reason TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS agent_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_name TEXT NOT NULL,
                    symbol TEXT,
                    confidence INTEGER NOT NULL,
                    bias TEXT,
                    summary TEXT,
                    reasons_json TEXT,
                    payload_json TEXT,
                    created_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS planner_watchlist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plan_session TEXT NOT NULL,
                    created_ist TEXT NOT NULL,
                    items_json TEXT NOT NULL,
                    global_cues_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signals_journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    risk_reward REAL NOT NULL,
                    confidence INTEGER NOT NULL,
                    qty_shares INTEGER NOT NULL,
                    agreeing_factors INTEGER NOT NULL,
                    reasons_json TEXT,
                    agent_scores_json TEXT,
                    status TEXT DEFAULT 'OPEN',
                    exit_price REAL,
                    realized_r REAL DEFAULT 0.0,
                    net_pnl_inr REAL DEFAULT 0.0,
                    created_ist TEXT NOT NULL,
                    closed_ist TEXT
                );

                CREATE TABLE IF NOT EXISTS paper_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_id INTEGER,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    initial_sl REAL NOT NULL,
                    current_sl REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    breakeven_moved INTEGER DEFAULT 0,
                    trail_active INTEGER DEFAULT 0,
                    charges_inr REAL DEFAULT 0.0,
                    status TEXT DEFAULT 'OPEN',
                    exit_price REAL,
                    net_pnl_inr REAL DEFAULT 0.0,
                    opened_ist TEXT NOT NULL,
                    closed_ist TEXT,
                    notes TEXT
                );

                CREATE TABLE IF NOT EXISTS strategy_stats (
                    strategy TEXT PRIMARY KEY,
                    trades INTEGER DEFAULT 0,
                    wins INTEGER DEFAULT 0,
                    win_rate_pct REAL DEFAULT 0.0,
                    avg_r REAL DEFAULT 0.0,
                    max_drawdown_pct REAL DEFAULT 0.0,
                    total_return_pct REAL DEFAULT 0.0,
                    bars_tested INTEGER DEFAULT 0,
                    timeframe_desc TEXT DEFAULT '',
                    enabled INTEGER DEFAULT 1,
                    disable_reason TEXT DEFAULT '',
                    updated_ist TEXT
                );

                CREATE TABLE IF NOT EXISTS alert_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    symbol TEXT,
                    message TEXT NOT NULL,
                    delivered INTEGER DEFAULT 0,
                    status_note TEXT,
                    created_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS candles_cache (
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    ts_epoch INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL,
                    PRIMARY KEY (symbol, timeframe, ts_epoch)
                );

                CREATE TABLE IF NOT EXISTS monitored_picks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_date TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    risk_reward REAL NOT NULL,
                    ltp_at_pick REAL NOT NULL,
                    status TEXT DEFAULT 'ACTIVE',
                    notified_events_json TEXT DEFAULT '[]',
                    created_ist TEXT NOT NULL,
                    updated_ist TEXT,
                    UNIQUE(trade_date, symbol)
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL DEFAULT 'BUY',
                    qty INTEGER DEFAULT 1,
                    buy_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'HOLDING',
                    notified_events_json TEXT DEFAULT '{}',
                    last_warning_ist TEXT DEFAULT '',
                    warning_reason TEXT DEFAULT '',
                    opened_ist TEXT NOT NULL,
                    updated_ist TEXT NOT NULL,
                    closed_ist TEXT DEFAULT ''
                );
                """
            )
            self.conn.commit()

    def upsert_news(self, items: List[Dict[str, Any]]) -> int:
        inserted = 0
        with self.lock:
            cur = self.conn.cursor()
            for it in items:
                cur.execute(
                    """
                    INSERT OR IGNORE INTO news_items
                    (uid, title, source, link, published_ist, ts_epoch, tickers_json, event_type, sentiment, strength, reason)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        it["uid"],
                        it["title"],
                        it["source"],
                        it.get("link", ""),
                        it.get("published_ist", ""),
                        float(it.get("ts_epoch", 0)),
                        json.dumps(it.get("tickers", [])),
                        it.get("event_type", "general"),
                        it.get("sentiment", "NEUTRAL"),
                        int(it.get("strength", 1)),
                        it.get("reason", ""),
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
            self.conn.commit()
        return inserted

    def get_recent_news(self, limit: int = 40, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.lock:
            cur = self.conn.cursor()
            rows = cur.execute(
                "SELECT * FROM news_items ORDER BY ts_epoch DESC LIMIT ?", (limit * 2,)
            ).fetchall()
        out = []
        sym_up = symbol.upper() if symbol else None
        for r in rows:
            tickers = json.loads(r["tickers_json"] or "[]")
            if sym_up and sym_up not in tickers:
                continue
            out.append({
                "uid": r["uid"],
                "title": r["title"],
                "source": r["source"],
                "link": r["link"],
                "published_ist": r["published_ist"],
                "ts_epoch": r["ts_epoch"],
                "tickers": tickers,
                "event_type": r["event_type"],
                "sentiment": r["sentiment"],
                "strength": r["strength"],
                "reason": r["reason"],
            })
            if len(out) >= limit:
                break
        return out

    def log_agent_run(self, result_dict: Dict[str, Any]):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO agent_logs
                (agent_name, symbol, confidence, bias, summary, reasons_json, payload_json, created_ist)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result_dict["agent_name"],
                    result_dict.get("symbol", ""),
                    int(result_dict.get("confidence", 0)),
                    result_dict.get("bias", "NEUTRAL"),
                    result_dict.get("summary", ""),
                    json.dumps(result_dict.get("reasons", [])),
                    json.dumps(result_dict.get("data", {})),
                    result_dict.get("timestamp_ist") or now_ist_str(),
                ),
            )
            self.conn.commit()

    def get_agent_logs(self, limit: int = 40, agent_name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.lock:
            cur = self.conn.cursor()
            if agent_name:
                rows = cur.execute(
                    "SELECT * FROM agent_logs WHERE agent_name = ? ORDER BY id DESC LIMIT ?",
                    (agent_name, limit),
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT * FROM agent_logs ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [
            {
                "id": r["id"],
                "agent_name": r["agent_name"],
                "symbol": r["symbol"],
                "confidence": r["confidence"],
                "bias": r["bias"],
                "summary": r["summary"],
                "reasons": json.loads(r["reasons_json"] or "[]"),
                "created_ist": r["created_ist"],
            }
            for r in rows
        ]

    def save_watchlist(self, session: str, items: List[Dict[str, Any]], global_cues: Dict[str, Any]):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO planner_watchlist (plan_session, created_ist, items_json, global_cues_json)
                VALUES (?, ?, ?, ?)
                """,
                (session, now_ist_str(), json.dumps(items), json.dumps(global_cues)),
            )
            self.conn.commit()

    def get_latest_watchlist(self) -> Dict[str, Any]:
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM planner_watchlist ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return {"plan_session": "NONE", "created_ist": "", "items": [], "global_cues": {}}
        return {
            "plan_session": row["plan_session"],
            "created_ist": row["created_ist"],
            "items": json.loads(row["items_json"]),
            "global_cues": json.loads(row["global_cues_json"]),
        }

    def save_signal(self, sig: Dict[str, Any]) -> int:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO signals_journal
                (symbol, strategy, direction, entry_price, stop_loss, target_1, target_2, risk_reward,
                 confidence, qty_shares, agreeing_factors, reasons_json, agent_scores_json, status, created_ist)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
                """,
                (
                    sig["symbol"],
                    sig["strategy"],
                    sig["direction"],
                    sig["entry"],
                    sig["sl"],
                    sig["t1"],
                    sig["t2"],
                    sig["rr"],
                    sig["confidence"],
                    sig["qty_shares"],
                    sig["agreeing_factors"],
                    json.dumps(sig.get("reasons", [])),
                    json.dumps(sig.get("agent_scores", {})),
                    now_ist_str(),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def get_signals_journal(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM signals_journal ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "symbol": r["symbol"],
                "strategy": r["strategy"],
                "direction": r["direction"],
                "entry_price": r["entry_price"],
                "stop_loss": r["stop_loss"],
                "target_1": r["target_1"],
                "target_2": r["target_2"],
                "risk_reward": r["risk_reward"],
                "confidence": r["confidence"],
                "qty_shares": r["qty_shares"],
                "agreeing_factors": r["agreeing_factors"],
                "reasons": json.loads(r["reasons_json"] or "[]"),
                "agent_scores": json.loads(r["agent_scores_json"] or "{}"),
                "status": r["status"],
                "exit_price": r["exit_price"],
                "realized_r": r["realized_r"],
                "net_pnl_inr": r["net_pnl_inr"],
                "created_ist": r["created_ist"],
                "closed_ist": r["closed_ist"],
            }
            for r in rows
        ]

    def close_signal(self, signal_id: int, status: str, exit_price: float, realized_r: float, net_pnl: float):
        with self.lock:
            self.conn.execute(
                """
                UPDATE signals_journal
                SET status = ?, exit_price = ?, realized_r = ?, net_pnl_inr = ?, closed_ist = ?
                WHERE id = ?
                """,
                (status, exit_price, realized_r, net_pnl, now_ist_str(), signal_id),
            )
            self.conn.commit()

    def upsert_strategy_stat(self, stat: Dict[str, Any]):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO strategy_stats
                (strategy, trades, wins, win_rate_pct, avg_r, max_drawdown_pct, total_return_pct,
                 bars_tested, timeframe_desc, enabled, disable_reason, updated_ist)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(strategy) DO UPDATE SET
                    trades=excluded.trades,
                    wins=excluded.wins,
                    win_rate_pct=excluded.win_rate_pct,
                    avg_r=excluded.avg_r,
                    max_drawdown_pct=excluded.max_drawdown_pct,
                    total_return_pct=excluded.total_return_pct,
                    bars_tested=excluded.bars_tested,
                    timeframe_desc=excluded.timeframe_desc,
                    enabled=excluded.enabled,
                    disable_reason=excluded.disable_reason,
                    updated_ist=excluded.updated_ist
                """,
                (
                    stat["strategy"],
                    stat["trades"],
                    stat["wins"],
                    stat["win_rate_pct"],
                    stat["avg_r"],
                    stat["max_drawdown_pct"],
                    stat["total_return_pct"],
                    stat.get("bars_tested", 0),
                    stat.get("timeframe_desc", ""),
                    1 if stat.get("enabled", True) else 0,
                    stat.get("disable_reason", ""),
                    now_ist_str(),
                ),
            )
            self.conn.commit()

    def get_strategy_stats(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM strategy_stats ORDER BY avg_r DESC").fetchall()
        return [
            {
                "strategy": r["strategy"],
                "trades": r["trades"],
                "wins": r["wins"],
                "win_rate_pct": r["win_rate_pct"],
                "avg_r": r["avg_r"],
                "max_drawdown_pct": r["max_drawdown_pct"],
                "total_return_pct": r["total_return_pct"],
                "bars_tested": r["bars_tested"],
                "timeframe_desc": r["timeframe_desc"],
                "enabled": bool(r["enabled"]),
                "disable_reason": r["disable_reason"],
                "updated_ist": r["updated_ist"],
            }
            for r in rows
        ]

    def cache_candles(self, symbol: str, timeframe: str, df) -> int:
        if df is None or df.empty:
            return 0
        count = 0
        with self.lock:
            cur = self.conn.cursor()
            for idx, row in df.iterrows():
                ts = int(idx.timestamp()) if hasattr(idx, "timestamp") else int(idx)
                cur.execute(
                    """
                    INSERT OR REPLACE INTO candles_cache (symbol, timeframe, ts_epoch, open, high, low, close, volume)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        symbol,
                        timeframe,
                        ts,
                        float(row["Open"]),
                        float(row["High"]),
                        float(row["Low"]),
                        float(row["Close"]),
                        float(row["Volume"]),
                    ),
                )
                count += 1
            self.conn.commit()
        return count

    def load_cached_candles(self, symbol: str, timeframe: str, days_back: int = 365):
        import pandas as pd

        cutoff = int((datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days_back)).timestamp())
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT ts_epoch, open, high, low, close, volume
                FROM candles_cache
                WHERE symbol = ? AND timeframe = ? AND ts_epoch >= ?
                ORDER BY ts_epoch ASC
                """,
                (symbol, timeframe, cutoff),
            ).fetchall()
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(
            [
                {
                    "Datetime": datetime.datetime.fromtimestamp(r["ts_epoch"], tz=IST),
                    "Open": r["open"],
                    "High": r["high"],
                    "Low": r["low"],
                    "Close": r["close"],
                    "Volume": r["volume"],
                }
                for r in rows
            ]
        ).set_index("Datetime")
        return df

    def log_alert(self, channel: str, symbol: str, message: str, delivered: bool, note: str):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO alert_history (channel, symbol, message, delivered, status_note, created_ist)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (channel, symbol, message, 1 if delivered else 0, note, now_ist_str()),
            )
            self.conn.commit()

    def get_alerts(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM alert_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                "id": r["id"],
                "channel": r["channel"],
                "symbol": r["symbol"],
                "message": r["message"],
                "delivered": bool(r["delivered"]),
                "status_note": r["status_note"],
                "created_ist": r["created_ist"],
            }
            for r in rows
        ]

    # Paper Trades CRUD
    def add_paper_trade(self, trade: Dict[str, Any]) -> int:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO paper_trades
                (signal_id, symbol, side, qty, entry_price, initial_sl, current_sl, target_1, target_2,
                 charges_inr, status, opened_ist, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)
                """,
                (
                    trade.get("signal_id"),
                    trade["symbol"],
                    trade["side"],
                    int(trade["qty"]),
                    float(trade["entry_price"]),
                    float(trade["initial_sl"]),
                    float(trade["current_sl"]),
                    float(trade["target_1"]),
                    float(trade["target_2"]),
                    float(trade.get("charges_inr", 0.0)),
                    now_ist_str(),
                    trade.get("notes", "PAPER DECISION-SUPPORT FILL"),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def get_paper_trades(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.lock:
            if status:
                rows = self.conn.execute(
                    "SELECT * FROM paper_trades WHERE status = ? ORDER BY id DESC", (status,)
                ).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM paper_trades ORDER BY id DESC LIMIT 60").fetchall()
        return [dict(r) for r in rows]

    def update_paper_trade_sl(self, trade_id: int, new_sl: float, breakeven_moved: bool, trail_active: bool):
        with self.lock:
            self.conn.execute(
                """
                UPDATE paper_trades
                SET current_sl = ?, breakeven_moved = ?, trail_active = ?
                WHERE id = ?
                """,
                (round(new_sl, 2), 1 if breakeven_moved else 0, 1 if trail_active else 0, trade_id),
            )
            self.conn.commit()

    def close_paper_trade(self, trade_id: int, exit_price: float, net_pnl: float, note: str = ""):
        with self.lock:
            self.conn.execute(
                """
                UPDATE paper_trades
                SET status = 'CLOSED', exit_price = ?, net_pnl_inr = ?, closed_ist = ?, notes = ?
                WHERE id = ?
                """,
                (round(exit_price, 2), round(net_pnl, 2), now_ist_str(), note, trade_id),
            )
            self.conn.commit()

    # Daily Monitored Picks & Deduplicated Push / Terminate Tracking
    def upsert_monitored_picks(self, trade_date: str, picks: List[Dict[str, Any]]):
        with self.lock:
            now_s = now_ist_str()
            for p in picks:
                self.conn.execute(
                    """
                    INSERT INTO monitored_picks
                    (trade_date, symbol, direction, entry_price, stop_loss, target_1, target_2, risk_reward, ltp_at_pick, status, created_ist, updated_ist)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
                    ON CONFLICT(trade_date, symbol) DO UPDATE SET
                        direction = excluded.direction,
                        entry_price = excluded.entry_price,
                        stop_loss = excluded.stop_loss,
                        target_1 = excluded.target_1,
                        target_2 = excluded.target_2,
                        risk_reward = excluded.risk_reward,
                        ltp_at_pick = excluded.ltp_at_pick,
                        updated_ist = excluded.updated_ist
                    """,
                    (
                        trade_date,
                        p["symbol"],
                        p["direction"],
                        float(p["entry"]),
                        float(p["sl"]),
                        float(p["t1"]),
                        float(p["t2"]),
                        float(p["rr"]),
                        float(p.get("ltp") or p["entry"]),
                        now_s,
                        now_s,
                    ),
                )
            self.conn.commit()

    def get_monitored_picks(self, trade_date: str) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM monitored_picks WHERE trade_date = ? ORDER BY ltp_at_pick ASC",
                (trade_date,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["notified_events"] = json.loads(d.pop("notified_events_json", "[]") or "[]")
            out.append(d)
        return out

    def record_monitored_pick_event(self, trade_date: str, symbol: str, event_key: str, new_status: Optional[str] = None):
        with self.lock:
            row = self.conn.execute(
                "SELECT notified_events_json, status FROM monitored_picks WHERE trade_date = ? AND symbol = ?",
                (trade_date, symbol),
            ).fetchone()
            if not row:
                return
            evts = json.loads(row["notified_events_json"] or "[]")
            if event_key not in evts:
                evts.append(event_key)
            status = new_status or row["status"]
            self.conn.execute(
                "UPDATE monitored_picks SET notified_events_json = ?, status = ?, updated_ist = ? WHERE trade_date = ? AND symbol = ?",
                (json.dumps(evts), status, now_ist_str(), trade_date, symbol),
            )
            self.conn.commit()

    def set_setting(self, key: str, value: Any):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_ist)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_ist = excluded.updated_ist
                """,
                (str(key), str(value), now_ist_str()),
            )
            self.conn.commit()

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.lock:
            row = self.conn.execute("SELECT value FROM app_settings WHERE key = ?", (str(key),)).fetchone()
        return row["value"] if row else default

    # Interactive Telegram User-Bought Positions (24x7/Intraday All-Agent Monitoring)
    def upsert_user_position(
        self,
        symbol: str,
        side: str,
        qty: int,
        buy_price: float,
        stop_loss: float,
        target_1: float,
        target_2: float,
    ) -> Dict[str, Any]:
        sym = symbol.strip().upper().replace(".NS", "")
        side_norm = "SELL" if str(side).upper() in ("SELL", "SHORT") else "BUY"
        now_s = now_ist_str()
        with self.lock:
            existing = self.conn.execute(
                "SELECT id FROM user_positions WHERE symbol = ? AND status IN ('HOLDING', 'SELL_WARNED') ORDER BY id DESC LIMIT 1",
                (sym,),
            ).fetchone()
            if existing:
                pos_id = int(existing["id"])
                self.conn.execute(
                    """
                    UPDATE user_positions
                    SET side = ?, qty = ?, buy_price = ?, stop_loss = ?, target_1 = ?, target_2 = ?,
                        status = 'HOLDING', notified_events_json = '{}', warning_reason = '', updated_ist = ?
                    WHERE id = ?
                    """,
                    (side_norm, max(1, int(qty)), float(buy_price), float(stop_loss), float(target_1), float(target_2), now_s, pos_id),
                )
            else:
                cur = self.conn.execute(
                    """
                    INSERT INTO user_positions
                    (symbol, side, qty, buy_price, stop_loss, target_1, target_2, status, notified_events_json, opened_ist, updated_ist)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'HOLDING', '{}', ?, ?)
                    """,
                    (sym, side_norm, max(1, int(qty)), float(buy_price), float(stop_loss), float(target_1), float(target_2), now_s, now_s),
                )
                pos_id = int(cur.lastrowid)
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM user_positions WHERE id = ?", (pos_id,)).fetchone()
        res = dict(row)
        res["notified_events"] = json.loads(res.pop("notified_events_json", "{}") or "{}")
        return res

    def get_active_user_positions(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM user_positions WHERE status IN ('HOLDING', 'SELL_WARNED') ORDER BY id DESC"
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            raw = d.pop("notified_events_json", "{}") or "{}"
            try:
                d["notified_events"] = json.loads(raw)
            except Exception:
                d["notified_events"] = {}
            out.append(d)
        return out

    def record_user_position_event(
        self,
        pos_id: int,
        event_key: str,
        ts_epoch: float,
        new_status: Optional[str] = None,
        warning_reason: Optional[str] = None,
    ):
        now_s = now_ist_str()
        with self.lock:
            row = self.conn.execute(
                "SELECT notified_events_json, status, warning_reason FROM user_positions WHERE id = ?",
                (int(pos_id),),
            ).fetchone()
            if not row:
                return
            try:
                evts = json.loads(row["notified_events_json"] or "{}")
                if not isinstance(evts, dict):
                    evts = {}
            except Exception:
                evts = {}
            evts[event_key] = float(ts_epoch)
            status = new_status or row["status"]
            reason = warning_reason if warning_reason is not None else row["warning_reason"]
            self.conn.execute(
                """
                UPDATE user_positions
                SET notified_events_json = ?, status = ?, last_warning_ist = ?, warning_reason = ?, updated_ist = ?
                WHERE id = ?
                """,
                (json.dumps(evts), status, now_s, reason, now_s, int(pos_id)),
            )
            self.conn.commit()

    def close_user_position(self, symbol: Optional[str] = None) -> List[str]:
        now_s = now_ist_str()
        with self.lock:
            if symbol:
                sym = symbol.strip().upper().replace(".NS", "")
                rows = self.conn.execute(
                    "SELECT id, symbol FROM user_positions WHERE symbol = ? AND status IN ('HOLDING', 'SELL_WARNED')",
                    (sym,),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT id, symbol FROM user_positions WHERE status IN ('HOLDING', 'SELL_WARNED')"
                ).fetchall()
            closed_syms = [r["symbol"] for r in rows]
            if closed_syms:
                if symbol:
                    self.conn.execute(
                        "UPDATE user_positions SET status = 'EXITED', closed_ist = ?, updated_ist = ? WHERE symbol = ? AND status IN ('HOLDING', 'SELL_WARNED')",
                        (now_s, now_s, symbol.strip().upper().replace(".NS", "")),
                    )
                else:
                    self.conn.execute(
                        "UPDATE user_positions SET status = 'EXITED', closed_ist = ?, updated_ist = ? WHERE status IN ('HOLDING', 'SELL_WARNED')",
                        (now_s, now_s),
                    )
                self.conn.commit()
        return closed_syms
