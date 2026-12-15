"""
core/telegram_monitor.py — Finalized Telegram Signal Formatter, Command Gateway &
User-Reported Position Risk Monitor.

Capabilities:
  1. Formats concise, high-signal finalized trade alerts (simulated/decision-support).
  2. Authenticates inbound Telegram chat IDs against configured allowlist.
  3. Parses structured & natural commands:
       - BOUGHT <SYMBOL> <PRICE> [QTY=<N>]
       - SOLD <SYMBOL> <PRICE> [QTY=<N>]
       - STATUS
       - MY POSITIONS
       - CLOSE <SYMBOL> [PRICE]
       - HELP
  4. Handles NSE/BSE exchange prefixes & ambiguity safely without guessing wrong exchange.
  5. Links BOUGHT/SOLD entries to latest matching finalized signal when present while
     ALWAYS preserving user fill price inside isolated `user_positions` (never touching `paper_positions`).
  6. Evaluates open user positions against market data & evaluates state transitions:
     HOLD, TARGET_NEAR, TARGET_HIT, STOP_LOSS_NEAR, STOP_LOSS_HIT, EXIT_WARNING,
     SETUP_INVALIDATED, MARKET_DATA_UNAVAILABLE, POSITION_CLOSED — with cooldown/hysteresis.
"""

from __future__ import annotations

import datetime
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from config import settings
from core.storage import AssistantStorage, now_ist_str

IST = ZoneInfo("Asia/Kolkata")

TERMINAL_OR_WARN_COOLDOWN_STATES = {
    "HOLD",
    "TARGET_NEAR",
    "STOP_LOSS_NEAR",
    "MARKET_DATA_UNAVAILABLE",
    "EXIT_WARNING",
}
IMMEDIATE_ALERT_STATES = {"TARGET_HIT", "STOP_LOSS_HIT", "SETUP_INVALIDATED"}


def format_finalized_trade_alert(signal: Dict[str, Any]) -> str:
    """Format a concise finalized trade alert without verbose debug spam."""
    sym = str(signal.get("symbol") or "").upper()
    ex = str(signal.get("exchange") or "NSE").upper()
    direction = str(signal.get("direction") or signal.get("decision") or "LONG").upper()
    strat = str(signal.get("strategy_id") or signal.get("strategy") or "CORE")
    entry = float(signal.get("entry_price") or signal.get("entry_trigger") or signal.get("entry") or 0.0)
    sl = float(signal.get("stop_loss") or signal.get("sl") or 0.0)
    t1 = float(signal.get("target_1") or signal.get("t1") or 0.0)
    t2 = float(signal.get("target_2") or signal.get("t2") or t1)
    rr = signal.get("risk_reward") or signal.get("rr") or "2.0"
    conf = signal.get("calibrated_probability")
    conf_str = f"{float(conf):.0f}%" if conf is not None else (f"{signal.get('confidence')}%" if signal.get("confidence") is not None else "N/A")
    regime = str(signal.get("market_regime") or "UNVERIFIED")
    rl_act = str(signal.get("rl_action") or direction)
    summary = str(signal.get("explanation") or signal.get("decision_explanation") or "Aligned setup passed risk gates.")[:140]

    return "\n".join([
        f"📡 DHANVIX — SIGNAL [{direction}] {ex}:{sym}",
        f"• Direction: {direction}",
        f"• Strategy: {strat}",
        f"• Regime: {regime}",
        f"• Conviction: {conf_str}",
        f"• Entry: ₹{entry:.2f}",
        f"• Stop Loss: ₹{sl:.2f}",
        f"• Target 1: ₹{t1:.2f}",
        f"• Target 2: ₹{t2:.2f}",
        f"• Risk/Reward: 1:{rr}",
        f"• Summary: {summary}",
        f"• Mode: RL {rl_act} [SIMULATED PAPER]",
        f"• Reply: '{'I shorted' if direction == 'SHORT' else 'I bought'} {sym} {entry:.2f}'",
    ])


def _extract_exchange_and_symbol(raw_token: str, orchestrator: Any = None) -> Tuple[Optional[str], str, bool]:
    """
    Parse optional exchange prefix/suffix (NSE:SYM, BSE:SYM, SYM.NS, SYM.BO).
    Returns (exchange_or_None, clean_symbol, is_ambiguous).
    """
    tok = str(raw_token or "").strip().upper()
    if not tok:
        return None, "", False
    if tok.startswith("BSE:"):
        return "BSE", tok[4:].replace(".BO", "").strip(), False
    if tok.startswith("NSE:"):
        return "NSE", tok[4:].replace(".NS", "").strip(), False
    if tok.endswith(".BO"):
        return "BSE", tok[:-3].strip(), False
    if tok.endswith(".NS"):
        return "NSE", tok[:-3].strip(), False

    clean = re.sub(r"[^A-Z0-9&-]", "", tok)
    if not clean:
        return None, "", False

    # Check if instrument registry knows both NSE and BSE under the same symbol code
    try:
        reg = getattr(orchestrator, "instrument_registry", None)
        if reg is None:
            from core.instruments import build_instrument_registry
            reg = build_instrument_registry()
        has_nse = reg.get(clean, exchange="NSE") is not None
        has_bse = reg.get(clean, exchange="BSE") is not None
        if has_nse and has_bse:
            return None, clean, True
        if has_bse and not has_nse:
            return "BSE", clean, False
    except Exception:
        pass
    return "NSE", clean, False


def parse_telegram_command(text: str) -> Dict[str, Any]:
    """Parse structured and lightweight natural-language Telegram trade messages."""
    raw = str(text or "").strip()
    low = raw.lower()
    if not raw:
        return {"command": "EMPTY"}

    if low in ("/start", "/help", "help", "commands"):
        return {"command": "HELP"}

    if low in ("my positions", "my position", "/positions", "positions", "my trades", "holdings", "what am i holding"):
        return {"command": "MY_POSITIONS"}

    if low in ("status", "/status"):
        return {"command": "STATUS"}

    # Strict: CLOSE <SYMBOL> [PRICE]
    m_close = re.match(
        r"^(?:/?close|/?exit)\s+(?:(?P<ex1>NSE|BSE)[:\s]+)?(?P<sym>[A-Za-z0-9.&-]+)(?:\s+(?:@|at\s+)?(?P<price>\d+(?:\.\d+)?))?$",
        raw,
        flags=re.IGNORECASE,
    )
    if m_close:
        sym_raw = f"{m_close.group('ex1')}:{m_close.group('sym')}" if m_close.group("ex1") else m_close.group("sym")
        return {
            "command": "CLOSE",
            "symbol_raw": sym_raw,
            "price": float(m_close.group("price")) if m_close.group("price") else None,
        }

    # Strict: BOUGHT <SYMBOL> <PRICE> [QTY=<N>]  (plus tolerant "I bought SYMBOL at PRICE")
    m_bought = re.match(
        r"^(?:/?bought|buyed|entered)\s+(?:(?P<ex1>NSE|BSE)[:\s]+)?(?P<sym>[A-Za-z0-9.&-]+)\s+(?:@|at\s+)?(?:₹|rs\.?)?\s*(?P<price>\d+(?:\.\d+)?)(?:\s+qty[=:\s]*(?P<qty>\d+))?$",
        raw,
        flags=re.IGNORECASE,
    )
    if m_bought:
        sym_raw = f"{m_bought.group('ex1')}:{m_bought.group('sym')}" if m_bought.group("ex1") else m_bought.group("sym")
        return {
            "command": "BOUGHT",
            "symbol_raw": sym_raw,
            "price": float(m_bought.group("price")),
            "qty": int(m_bought.group("qty")) if m_bought.group("qty") else None,
        }

    # Strict: SOLD <SYMBOL> <PRICE> [QTY=<N>]
    m_sold = re.match(
        r"^(?:/?sold)\s+(?:(?P<ex1>NSE|BSE)[:\s]+)?(?P<sym>[A-Za-z0-9.&-]+)(?:\s+(?:@|at\s+)?(?:₹|rs\.?)?\s*(?P<price>\d+(?:\.\d+)?))?(?:\s+qty[=:\s]*(?P<qty>\d+))?$",
        raw,
        flags=re.IGNORECASE,
    )
    if m_sold:
        sym_raw = f"{m_sold.group('ex1')}:{m_sold.group('sym')}" if m_sold.group("ex1") else m_sold.group("sym")
        return {
            "command": "SOLD",
            "symbol_raw": sym_raw,
            "price": float(m_sold.group("price")) if m_sold.group("price") else None,
            "qty": int(m_sold.group("qty")) if m_sold.group("qty") else None,
        }

    return {"command": "FREE_TEXT", "raw": raw}


def evaluate_user_positions(
    storage: AssistantStorage,
    orchestrator: Any,
    now_dt: Optional[datetime.datetime] = None,
    cooldown_seconds: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Evaluate all open user-reported positions against live market data and emit
    hysteresis-controlled Telegram notifications across standardized states:
      HOLD, TARGET_NEAR, TARGET_HIT, STOP_LOSS_NEAR, STOP_LOSS_HIT,
      EXIT_WARNING, SETUP_INVALIDATED, MARKET_DATA_UNAVAILABLE.
    """
    positions = storage.get_active_user_positions()
    if not positions:
        return {"checked": 0, "alerts": [], "states": {}}

    dt = now_dt or datetime.datetime.now(IST)
    hhmm = dt.strftime("%H:%M")
    now_ep = time.time()
    cd_sec = int(cooldown_seconds if cooldown_seconds is not None else settings.alerts.TELEGRAM_ALERT_COOLDOWN_SECONDS)
    alerts_out: List[str] = []
    states: Dict[int, str] = {}

    for pos in positions:
        pid = int(pos["id"])
        sym = str(pos["symbol"]).upper()
        ex = str(pos.get("exchange") or "NSE").upper()
        is_buy = str(pos.get("side") or "BUY").upper() != "SELL"
        entry = float(pos.get("buy_price") or 0.0)
        qty = max(1, int(pos.get("qty") or 1))
        sl = float(pos.get("stop_loss") or 0.0)
        t1 = float(pos.get("target_1") or 0.0)
        prev_state = str(pos.get("monitoring_state") or "HOLD").upper()
        last_alert_state = str(pos.get("last_alert_state") or "").upper()
        last_alert_ep = float(pos.get("last_alert_epoch") or 0.0)

        # Acquire live quote/bars for the position's explicit exchange
        ltp = 0.0
        bundle = None
        try:
            q = orchestrator.market_adapter.get_quote(sym, exchange=ex) if hasattr(orchestrator, "market_adapter") else None
            ltp = float((q or {}).get("ltp") or 0.0)
        except Exception:
            ltp = 0.0

        if ltp <= 0 and hasattr(orchestrator, "latest_quotes"):
            ltp = float((orchestrator.latest_quotes.get(sym) or {}).get("ltp") or 0.0)

        try:
            if hasattr(orchestrator, "analyze_symbol"):
                bundle = orchestrator.analyze_symbol(
                    sym, timeframe="5m", exchange=ex, enforce_time_rules=False, set_active=False, prefer_cache=True
                )
                if ltp <= 0:
                    ltp = float(((bundle or {}).get("indicators") or {}).get("ltp") or 0.0)
        except Exception:
            bundle = None

        if ltp <= 0:
            new_state = "MARKET_DATA_UNAVAILABLE"
            reason = f"Live {ex}:{sym} quote unavailable."
            states[pid] = new_state
            storage.update_user_position_fields(pid, {
                "monitoring_state": new_state,
                "warning_reason": reason,
                "updated_ist": now_ist_str(),
            })
            if prev_state != new_state or (now_ep - last_alert_ep) >= cd_sec:
                msg = "\n".join([
                    f"⚠️ MARKET DATA UNAVAILABLE ({ex}:{sym})",
                    f"• Your Entry: ₹{entry:.2f}",
                    "• Action: Monitor manually until market data feed recovers.",
                ])
                if hasattr(orchestrator, "alerts"):
                    orchestrator.alerts.broadcast(
                        msg,
                        symbol=sym,
                        channels=["TELEGRAM"],
                        title=f"Feed Warning: {sym}",
                        priority="default",
                        dedup_key=f"tg_upos_nodata_{pid}_{int(now_ep // max(60, cd_sec))}",
                    )
                storage.update_user_position_fields(pid, {"last_alert_state": new_state, "last_alert_epoch": now_ep})
                alerts_out.append(msg)
            continue

        pnl_inr = round(((ltp - entry) if is_buy else (entry - ltp)) * qty, 2)
        pnl_pct = round(((ltp - entry) / max(0.05, entry)) * 100.0 * (1 if is_buy else -1), 2)
        ind = (bundle or {}).get("indicators") or {}
        atr = max(0.25, float(ind.get("atr") or abs(entry - sl) or (entry * 0.01)))

        # Determine priority monitoring state
        sl_hit = (ltp <= sl) if is_buy else (ltp >= sl)
        t1_hit = (ltp >= t1) if is_buy else (ltp <= t1)
        sl_dist = (ltp - sl) if is_buy else (sl - ltp)
        t1_dist = (t1 - ltp) if is_buy else (ltp - t1)
        sl_near_thresh = max(ltp * 0.0035, 0.35 * atr)
        t1_near_thresh = max(ltp * 0.0035, 0.35 * atr)

        vwap = float(ind.get("vwap") or 0.0)
        ema9 = float(ind.get("ema9") or 0.0)
        ema21 = float(ind.get("ema21") or 0.0)
        setup_invalidated = bool(
            vwap > 0 and ema9 > 0 and ema21 > 0 and (
                (is_buy and ltp < vwap * 0.994 and ema9 < ema21)
                or (not is_buy and ltp > vwap * 1.006 and ema9 > ema21)
            )
        )

        cal_ex = orchestrator.market_calendar.evaluate_exchange(ex, now=dt) if hasattr(orchestrator, "market_calendar") else {"is_open": False, "session": {}}
        force_exit_window = bool(cal_ex.get("is_open") and (cal_ex.get("session") or {}).get("window_status") == "FORCE_EXIT_1510")

        new_status = pos.get("status") or "HOLDING"
        reason = "Within risk bounds"
        if sl_hit:
            new_state = "STOP_LOSS_HIT"
            new_status = "SELL_WARNED"
            reason = f"Stop-Loss hit (₹{ltp:.2f} vs SL ₹{sl:.2f})"
        elif t1_hit:
            new_state = "TARGET_HIT"
            reason = f"Target 1 hit (₹{ltp:.2f} vs T1 ₹{t1:.2f})"
        elif force_exit_window:
            new_state = "EXIT_WARNING"
            new_status = "SELL_WARNED"
            reason = f"Intraday square-off window ({hhmm} IST)"
        elif setup_invalidated:
            new_state = "SETUP_INVALIDATED"
            new_status = "SELL_WARNED"
            reason = "Setup invalidated: VWAP & EMA9/21 trend reversed"
        elif 0 < sl_dist <= sl_near_thresh:
            new_state = "STOP_LOSS_NEAR"
            reason = f"Price near SL (₹{ltp:.2f}, SL ₹{sl:.2f})"
        elif 0 < t1_dist <= t1_near_thresh:
            new_state = "TARGET_NEAR"
            reason = f"Approaching T1 (₹{ltp:.2f}, T1 ₹{t1:.2f})"
        else:
            new_state = "HOLD"
            new_status = "HOLDING"
            reason = "Healthy structure; holding position"

        states[pid] = new_state
        storage.update_user_position_fields(pid, {
            "monitoring_state": new_state,
            "status": new_status,
            "last_ltp": round(ltp, 2),
            "unrealized_pnl_inr": pnl_inr,
            "warning_reason": reason if new_state != "HOLD" else "",
            "updated_ist": now_ist_str(),
        })

        # Send Telegram alert only on actionable state transition or expired cooldown for warnings (never spam unchanged HOLD)
        if new_state == "HOLD":
            continue

        state_changed = new_state != last_alert_state
        cooldown_elapsed = (now_ep - last_alert_ep) >= cd_sec
        should_notify = (state_changed and new_state in IMMEDIATE_ALERT_STATES) or state_changed or cooldown_elapsed
        if should_notify:
            label = new_state.replace("_", " ")
            msg = (
                f"{label}: {ex}:{sym} ({'LONG' if is_buy else 'SHORT'})\n"
                f"LTP: ₹{ltp:.2f} | Entry: ₹{entry:.2f} | P&L: ₹{pnl_inr:+,.2f} ({pnl_pct:+.2f}%)\n"
                f"SL: ₹{sl:.2f} | T1: ₹{t1:.2f} | {reason}\n"
                f"Reply: CLOSE {sym} {ltp:.2f}"
            )
            if hasattr(orchestrator, "alerts"):
                orchestrator.alerts.broadcast(
                    msg,
                    symbol=f"{sym}_{new_state}",
                    channels=["TELEGRAM", "NTFY"] if new_state in IMMEDIATE_ALERT_STATES else ["TELEGRAM"],
                    title=f"{label}: {ex}:{sym}",
                    priority="urgent" if new_state in ("STOP_LOSS_HIT", "EXIT_WARNING") else "high",
                    dedup_key=f"tg_pos_{pid}_{new_state}_{int(now_ep // max(60, cd_sec))}",
                )
            storage.update_user_position_fields(pid, {
                "last_alert_state": new_state,
                "last_alert_epoch": now_ep,
                "last_warning_ist": now_ist_str(),
            })
            alerts_out.append(msg)

    return {"checked": len(positions), "alerts": alerts_out, "states": states}


def handle_authorized_telegram_message(
    *,
    text: str,
    chat_id: str,
    storage: AssistantStorage,
    orchestrator: Any,
    update_id: Optional[str] = None,
    sender_name: str = "",
) -> Dict[str, Any]:
    """
    Authenticate inbound Telegram sender, deduplicate update_id, execute structured
    trade monitoring commands cleanly against `user_positions` (isolated from paper trading),
    and audit log every interaction in `telegram_messages`.
    """
    cid = str(chat_id or "").strip()
    uid = str(update_id).strip() if update_id else None

    if uid and storage.has_telegram_update_id(uid):
        return {"ok": True, "duplicate": True, "authorized": True, "reply": ""}

    allowed = set(settings.alerts.allowed_telegram_chat_ids())
    if not allowed or cid not in allowed:
        storage.record_telegram_message(
            update_id=uid,
            chat_id=cid or "UNKNOWN",
            sender_name=sender_name,
            direction="INBOUND",
            command="UNAUTHORIZED",
            raw_text=text,
            response_text="",
            authorized=False,
            status="REJECTED_UNAUTHORIZED",
        )
        return {"ok": False, "authorized": False, "ignored": True, "reply": ""}

    parsed = parse_telegram_command(text)
    cmd = parsed["command"]

    if cmd == "HELP":
        reply = "\n".join([
            "DHANVIX BY CMS · Position & Signal Commands",
            "• BOUGHT <SYMBOL> <PRICE> — Start tracking real fill @ exact PRICE",
            "• SOLD <SYMBOL> <PRICE> — Record short entry or exit open position @ PRICE",
            "• CLOSE <SYMBOL> [PRICE] — Close tracked position & compute P&L",
            "• MY POSITIONS — Live P&L & risk status of open user holdings",
            "• STATUS — Exchange status, open positions & paper summary",
            "• HELP — Show this command reference",
            "Use NSE:SYMBOL or BSE:SYMBOL when a symbol trades on both exchanges.",
        ])
        storage.record_telegram_message(
            update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
            command="HELP", raw_text=text, response_text=reply, authorized=True, status="PROCESSED",
        )
        return {"ok": True, "authorized": True, "command": "HELP", "reply": reply}

    if cmd == "MY_POSITIONS":
        active = storage.get_active_user_positions()
        if not active:
            reply = "No open user-reported positions. Reply `BOUGHT SYMBOL PRICE` after executing a trade."
        else:
            lines = [f"OPEN USER POSITIONS ({len(active)}) [ISOLATED FROM PAPER]:"]
            for p in active:
                sym = str(p["symbol"]).upper()
                ex = str(p.get("exchange") or "NSE").upper()
                entry = float(p.get("buy_price") or 0.0)
                qty = max(1, int(p.get("qty") or 1))
                ltp = float(p.get("last_ltp") or ((orchestrator.latest_quotes.get(sym) or {}).get("ltp") if hasattr(orchestrator, "latest_quotes") else 0.0) or entry)
                is_buy = str(p.get("side") or "BUY").upper() != "SELL"
                pnl = round(((ltp - entry) if is_buy else (entry - ltp)) * qty, 2)
                state = str(p.get("monitoring_state") or "HOLD")
                lines.append(
                    f"• {ex}:{sym} {'LONG' if is_buy else 'SHORT'} x{qty} @ ₹{entry:.2f} | Now ₹{ltp:.2f} ({pnl:+,.2f}) | SL ₹{float(p['stop_loss']):.2f} | T1 ₹{float(p['target_1']):.2f} [{state}]"
                )
            reply = "\n".join(lines)
        storage.record_telegram_message(
            update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
            command="MY_POSITIONS", raw_text=text, response_text=reply, authorized=True, status="PROCESSED",
        )
        return {"ok": True, "authorized": True, "command": "MY_POSITIONS", "reply": reply}

    if cmd == "STATUS":
        cal = orchestrator.market_calendar.get_market_status() if hasattr(orchestrator, "market_calendar") else {}
        nse_lbl = (cal.get("exchanges", {}).get("NSE") or {}).get("status_label", cal.get("status_label", "NSE UNKNOWN"))
        bse_lbl = (cal.get("exchanges", {}).get("BSE") or {}).get("status_label", "BSE UNKNOWN")
        active_user = storage.get_active_user_positions()
        paper_open = storage.get_paper_positions(limit=20, statuses=("PENDING", "OPEN", "PARTIALLY_CLOSED"))
        acct = storage.get_or_create_paper_account("default_paper")
        reply = "\n".join([
            f"DHANVIX STATUS · {nse_lbl} | {bse_lbl}",
            f"User Holdings Tracked: {len(active_user)} | Paper Simulated Open: {len(paper_open)}",
            f"Paper Equity: ₹{float(acct['equity_inr']):,.2f} (Realized ₹{float(acct['realized_pnl_inr']):+,.2f})",
            "Use MY POSITIONS for detailed user P&L.",
        ])
        storage.record_telegram_message(
            update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
            command="STATUS", raw_text=text, response_text=reply, authorized=True, status="PROCESSED",
        )
        return {"ok": True, "authorized": True, "command": "STATUS", "reply": reply}

    if cmd == "CLOSE":
        ex, clean_sym, is_ambig = _extract_exchange_and_symbol(parsed["symbol_raw"], orchestrator)
        matches = storage.find_user_positions_by_symbol(clean_sym, exchange=ex if not is_ambig else None)
        if not matches:
            reply = f"No active tracked user position found for {clean_sym}."
            storage.record_telegram_message(
                update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
                command="CLOSE", raw_text=text, response_text=reply, symbol=clean_sym, exchange=ex,
                authorized=True, status="NOT_FOUND",
            )
            return {"ok": True, "authorized": True, "command": "CLOSE", "reply": reply}
        if len(matches) > 1 and is_ambig:
            exs = ", ".join(f"{m.get('exchange', 'NSE')}:{m['symbol']}" for m in matches)
            reply = f"Multiple active positions match {clean_sym} ({exs}). Reply e.g. `CLOSE NSE:{clean_sym}`."
            storage.record_telegram_message(
                update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
                command="CLOSE", raw_text=text, response_text=reply, symbol=clean_sym,
                authorized=True, status="AMBIGUOUS",
            )
            return {"ok": True, "authorized": True, "command": "CLOSE", "reply": reply}
        target = matches[0]
        closed = storage.close_user_position_by_id(target["id"], exit_price=parsed.get("price"), exit_reason="TELEGRAM_CLOSE")
        reply = (
            f"POSITION CLOSED: {closed.get('exchange', 'NSE')}:{closed['symbol']} @ ₹{float(closed['exit_price']):.2f} | "
            f"Realized P&L: ₹{float(closed['realized_pnl_inr']):+,.2f}"
        )
        storage.record_telegram_message(
            update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
            command="CLOSE", raw_text=text, response_text=reply, symbol=closed["symbol"],
            exchange=closed.get("exchange", "NSE"), authorized=True, status="PROCESSED",
        )
        return {"ok": True, "authorized": True, "command": "CLOSE", "reply": reply, "position": closed}

    if cmd in ("BOUGHT", "SOLD"):
        ex, clean_sym, is_ambig = _extract_exchange_and_symbol(parsed["symbol_raw"], orchestrator)
        price = parsed.get("price")

        # For SOLD: first check if an active LONG user position exists to close cleanly
        if cmd == "SOLD":
            matches = storage.find_user_positions_by_symbol(clean_sym, exchange=ex if not is_ambig else None)
            long_matches = [m for m in matches if str(m.get("side") or "BUY").upper() != "SELL"]
            if long_matches:
                target = long_matches[0]
                closed = storage.close_user_position_by_id(target["id"], exit_price=price, exit_reason="TELEGRAM_SOLD")
                reply = (
                    f"POSITION CLOSED: {closed.get('exchange', 'NSE')}:{closed['symbol']} @ ₹{float(closed['exit_price']):.2f} | "
                    f"Realized P&L: ₹{float(closed['realized_pnl_inr']):+,.2f}"
                )
                storage.record_telegram_message(
                    update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
                    command="SOLD_CLOSE", raw_text=text, response_text=reply, symbol=closed["symbol"],
                    exchange=closed.get("exchange", "NSE"), authorized=True, status="PROCESSED",
                )
                return {"ok": True, "authorized": True, "command": "SOLD", "reply": reply, "position": closed}

        if price is None or float(price) <= 0:
            reply = f"Specify your fill price cleanly: `{cmd} {clean_sym} <PRICE>`."
            storage.record_telegram_message(
                update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
                command=cmd, raw_text=text, response_text=reply, symbol=clean_sym,
                authorized=True, status="INVALID_ARGS",
            )
            return {"ok": False, "authorized": True, "command": cmd, "reply": reply}

        # Resolve latest matching finalized signal for context while checking exchange disambiguation
        sigs = storage.get_signals_journal(limit=40)
        matched_sig = next(
            (s for s in sigs if s.get("symbol") == clean_sym and (is_ambig or s.get("exchange", "NSE") == ex)),
            None,
        )
        if is_ambig:
            if matched_sig:
                ex = str(matched_sig.get("exchange") or "NSE").upper()
            else:
                reply = f"{clean_sym} exists on both NSE and BSE. Reply `BOUGHT NSE:{clean_sym} {price:.2f}` or `BOUGHT BSE:{clean_sym} {price:.2f}`."
                storage.record_telegram_message(
                    update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
                    command=cmd, raw_text=text, response_text=reply, symbol=clean_sym,
                    authorized=True, status="AMBIGUOUS",
                )
                return {"ok": False, "authorized": True, "command": cmd, "reply": reply}

        fill_px = round(float(price), 2)
        side = "BUY" if cmd == "BOUGHT" else "SELL"
        risk_dist = round(max(0.5, fill_px * 0.012), 2)
        sl = round(fill_px - risk_dist if side == "BUY" else fill_px + risk_dist, 2)
        t1 = round(fill_px + 3.0 * risk_dist if side == "BUY" else max(0.05, fill_px - 3.0 * risk_dist), 2)
        t2 = round(fill_px + 4.0 * risk_dist if side == "BUY" else max(0.05, fill_px - 4.0 * risk_dist), 2)
        linked_sig_id = None
        if matched_sig:
            sig_sl = float(matched_sig.get("stop_loss") or 0.0)
            sig_t1 = float(matched_sig.get("target_1") or 0.0)
            sig_t2 = float(matched_sig.get("target_2") or sig_t1)
            if (side == "BUY" and 0 < sig_sl < fill_px and sig_t1 > fill_px) or (side == "SELL" and sig_sl > fill_px and 0 < sig_t1 < fill_px):
                sl, t1, t2 = round(sig_sl, 2), round(sig_t1, 2), round(sig_t2, 2)
            linked_sig_id = matched_sig.get("id")

        qty = int(parsed.get("qty") or max(1, int(round(10_000.0 / max(1.0, fill_px)))))
        pos = storage.upsert_user_position(
            symbol=clean_sym,
            side=side,
            qty=qty,
            buy_price=fill_px,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
            exchange=ex or "NSE",
            trade_source="TELEGRAM",
            linked_signal_id=linked_sig_id,
            chat_id=cid,
        )
        storage.set_setting("telegram_pos_pulse_enabled", "true")
        link_note = f" (Linked signal #{linked_sig_id})" if linked_sig_id else ""
        reply = "\n".join([
            f"TRACKING ACTIVE: {ex}:{clean_sym} {'LONG' if side == 'BUY' else 'SHORT'} x{qty} @ ₹{fill_px:.2f}{link_note}",
            f"SL: ₹{sl:.2f} | T1: ₹{t1:.2f} | T2: ₹{t2:.2f} | Status: HOLD",
            "Live 5s Pulse: Sending GOOD/BAD POSITION updates every 5s while market is open.",
            f"Reply `CLOSE {clean_sym}` (or `Stop pulse`) to stop updates.",
        ])
        storage.record_telegram_message(
            update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
            command=cmd, raw_text=text, response_text=reply, symbol=clean_sym,
            exchange=ex or "NSE", authorized=True, status="PROCESSED",
        )
        return {"ok": True, "authorized": True, "command": cmd, "reply": reply, "position": pos}

    # Fallback to existing orchestrator handler for rich natural language
    if hasattr(orchestrator, "_handle_telegram_query"):
        reply = str(orchestrator._handle_telegram_query(text))
    else:
        reply = "Send HELP for supported trade monitoring commands."
    storage.record_telegram_message(
        update_id=uid, chat_id=cid, sender_name=sender_name, direction="INBOUND",
        command="FREE_TEXT", raw_text=text, response_text=reply, authorized=True, status="PROCESSED",
    )
    return {"ok": True, "authorized": True, "command": "FREE_TEXT", "reply": reply}
