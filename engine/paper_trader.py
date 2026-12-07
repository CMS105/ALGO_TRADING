"""
engine/paper_trader.py — Preserved Legacy Paper-Trading Manager (Superseded by core/paper_trading.py).

NOTE: Retained strictly for backwards-compatibility with legacy call sites. All Work 07
isolated 1X simulated paper-trading workflows, lifecycle transitions, cost accounting, and RL
feedback logging are implemented in `core.paper_trading.PaperTradingEngine`.
"""

import datetime
from typing import Any, Dict, List, Optional
from loguru import logger

from adapters.alert_adapter import AlertDispatcher
from agents.risk_agent import RiskAgent, compute_nse_cash_intraday_charges
from config import settings
from core.storage import AssistantStorage, IST


class PaperTradeManager:
    def __init__(
        self,
        storage: AssistantStorage,
        risk_agent: RiskAgent,
        alerts: Optional[AlertDispatcher] = None,
    ):
        self.storage = storage
        self.risk_agent = risk_agent
        self.alerts = alerts

    def get_daily_stats(self, quotes_by_symbol: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
        today_prefix = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        all_trades = self.storage.get_paper_trades()
        today_trades = [t for t in all_trades if (t.get("opened_ist") or "").startswith(today_prefix)]
        closed_all = [t for t in all_trades if t["status"] == "CLOSED"]
        closed_today = [t for t in today_trades if t["status"] == "CLOSED"]
        daily_pnl = sum(float(t.get("net_pnl_inr", 0.0)) for t in closed_today)
        open_trades = [t for t in all_trades if t["status"] == "OPEN"]

        wins = sum(1 for t in closed_all if float(t.get("net_pnl_inr", 0.0)) > 0.0)
        losses = sum(1 for t in closed_all if float(t.get("net_pnl_inr", 0.0)) <= 0.0)
        closed_count = len(closed_all)
        win_rate_pct = round((wins / closed_count) * 100.0, 1) if closed_count > 0 else None

        used_capital = 0.0
        unrealized_mtm = 0.0
        for t in open_trades:
            qty = int(t["qty"])
            entry = float(t["entry_price"])
            used_capital += qty * entry
            sym = str(t["symbol"]).upper()
            q = (quotes_by_symbol or {}).get(sym)
            ltp = float(q.get("ltp", 0.0)) if q else 0.0
            if ltp > 0:
                mult = 1.0 if str(t["side"]).upper() == "LONG" else -1.0
                unrealized_mtm += (ltp - entry) * qty * mult

        cap = settings.trading.CAPITAL_INR
        loss_cap = -(cap * (settings.trading.DAILY_LOSS_CAP_PCT / 100.0))
        risk_budget = round(cap * (min(1.0, settings.trading.MAX_RISK_PER_TRADE_PCT) / 100.0), 2)
        return {
            "capital_inr": round(cap, 2),
            "used_capital_inr": round(used_capital, 2),
            "available_capital_inr": round(max(0.0, cap - used_capital), 2),
            "risk_budget_per_trade_inr": risk_budget,
            "max_risk_per_trade_pct": min(1.0, settings.trading.MAX_RISK_PER_TRADE_PCT),
            "trades_today": len(today_trades),
            "max_trades_per_day": settings.trading.MAX_TRADES_PER_DAY,
            "open_count": len(open_trades),
            "closed_count": closed_count,
            "wins": wins,
            "losses": losses,
            "win_rate_pct": win_rate_pct,
            "daily_realized_pnl_inr": round(daily_pnl, 2),
            "unrealized_mtm_inr": round(unrealized_mtm, 2),
            "session_total_pnl_inr": round(daily_pnl + unrealized_mtm, 2),
            "daily_loss_cap_inr": round(loss_cap, 2),
            "daily_loss_cap_pct": settings.trading.DAILY_LOSS_CAP_PCT,
            "daily_locked": daily_pnl <= loss_cap,
            "trading_mode": settings.trading.TRADING_MODE,
            "live_orders_enabled": settings.trading.ALLOW_LIVE_ORDERS,
        }

    def open_paper_trade(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        stop_loss: float,
        target_1: float,
        target_2: float,
        atr: float,
        strategy: str = "CONFLUENCE",
        signal_id: Optional[int] = None,
        enforce_time_rules: bool = False,
        requested_qty: Optional[int] = None,
    ) -> Dict[str, Any]:
        norm_side = side.strip().upper()
        if norm_side == "BUY":
            norm_side = "LONG"
        elif norm_side == "SELL":
            norm_side = "SHORT"
        stats = self.get_daily_stats()
        risk_res = self.risk_agent.evaluate_trade(
            symbol=symbol,
            direction=norm_side,
            entry_price=entry_price,
            stop_loss=stop_loss,
            target_1=target_1,
            atr=atr,
            trigger_price=entry_price,
            trades_today=stats["trades_today"],
            daily_pnl_inr=stats["daily_realized_pnl_inr"],
            enforce_time_rules=enforce_time_rules,
            requested_qty=requested_qty,
        )
        verdict = risk_res.data
        if not verdict.get("approved", False):
            return {
                "ok": False,
                "error": "; ".join(verdict.get("veto_reasons", ["Risk vetoed trade"])),
                "vetoes": verdict.get("veto_reasons", ["Risk vetoed trade"]),
                "risk": verdict,
            }

        qty = int(verdict["position_size_shares"])
        charges = compute_nse_cash_intraday_charges(entry_price, target_1, qty)["total"]
        tid = self.storage.add_paper_trade(
            {
                "signal_id": signal_id,
                "symbol": symbol.upper(),
                "side": norm_side,
                "qty": qty,
                "entry_price": round(entry_price, 2),
                "initial_sl": round(stop_loss, 2),
                "current_sl": round(stop_loss, 2),
                "target_1": round(target_1, 2),
                "target_2": round(target_2, 2),
                "charges_inr": charges,
                "notes": f"PAPER ({strategy}) | 1% risk ₹{verdict['risk_amount_inr']:.0f}",
            }
        )
        msg = (
            f"📋 *PAPER {norm_side} {symbol.upper()}* x {qty} sh @ ₹{entry_price:.2f}\n"
            f"SL: ₹{stop_loss:.2f} | T1: ₹{target_1:.2f} | T2: ₹{target_2:.2f}\n"
            f"Risk: ₹{verdict['risk_amount_inr']:.2f} | Est Charges: ₹{charges:.2f}\n"
            f"_(Decision-support paper fill — NO live auto-execution)_"
        )
        if self.alerts:
            self.alerts.broadcast(msg, symbol=symbol.upper())

        return {"ok": True, "trade_id": tid, "qty": qty, "charges_inr": charges, "risk": verdict}

    def mark_to_market_and_trail(self, quotes_by_symbol: Dict[str, Dict[str, Any]], atr_by_symbol: Dict[str, float]) -> List[str]:
        events: List[str] = []
        open_trades = self.storage.get_paper_trades(status="OPEN")
        now_dt = datetime.datetime.now(IST)
        hhmm = now_dt.strftime("%H:%M")

        for t in open_trades:
            sym = t["symbol"]
            q = quotes_by_symbol.get(sym)
            if not q or q.get("ltp", 0) <= 0:
                continue
            ltp = float(q["ltp"])
            entry = float(t["entry_price"])
            init_sl = float(t["initial_sl"])
            curr_sl = float(t["current_sl"])
            risk_sh = max(0.05, abs(entry - init_sl))
            atr = max(0.5, atr_by_symbol.get(sym, risk_sh))
            side = t["side"]
            qty = int(t["qty"])

            # 3:10 PM Force Exit Alert before broker MIS auto square-off
            if hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME and hhmm <= "15:25":
                alert_txt = f"⏰ 3:10 PM FORCE EXIT ALERT: {sym} ({side} {qty} sh) @ ₹{ltp:.2f} — square off manually before broker cutoff."
                events.append(alert_txt)
                if self.alerts:
                    self.alerts.broadcast(alert_txt, symbol=sym)

            if side == "LONG":
                cur_r = (ltp - entry) / risk_sh
                # Move SL to cost at 1R
                if cur_r >= 1.0 and not t["breakeven_moved"] and curr_sl < entry:
                    curr_sl = entry
                    self.storage.update_paper_trade_sl(t["id"], curr_sl, True, bool(t["trail_active"]))
                    events.append(f"🛡️ {sym} +1R hit: SL moved to cost ₹{curr_sl:.2f}")
                # Trail by 1.5x ATR beyond 1.3R
                if cur_r >= 1.3:
                    trail_sl = round(ltp - 1.5 * atr, 2)
                    if trail_sl > curr_sl:
                        curr_sl = trail_sl
                        self.storage.update_paper_trade_sl(t["id"], curr_sl, True, True)
                        events.append(f"📈 {sym} ATR trail raised SL -> ₹{curr_sl:.2f}")

                # Check exit triggers
                if ltp <= curr_sl:
                    self._finalize_close(t, curr_sl, "SL_HIT" if curr_sl < entry else ("BE_EXIT" if curr_sl == entry else "TRAIL_SL"))
                    events.append(f"🔴 Closed {sym} LONG @ ₹{curr_sl:.2f}")
                elif ltp >= float(t["target_2"]):
                    self._finalize_close(t, float(t["target_2"]), "TARGET_2")
                    events.append(f"🏆 Closed {sym} LONG at Target 2 ₹{t['target_2']:.2f}")
            else:
                cur_r = (entry - ltp) / risk_sh
                if cur_r >= 1.0 and not t["breakeven_moved"] and curr_sl > entry:
                    curr_sl = entry
                    self.storage.update_paper_trade_sl(t["id"], curr_sl, True, bool(t["trail_active"]))
                    events.append(f"🛡️ {sym} +1R hit: SL moved to cost ₹{curr_sl:.2f}")
                if cur_r >= 1.3:
                    trail_sl = round(ltp + 1.5 * atr, 2)
                    if trail_sl < curr_sl:
                        curr_sl = trail_sl
                        self.storage.update_paper_trade_sl(t["id"], curr_sl, True, True)
                        events.append(f"📉 {sym} ATR trail lowered SL -> ₹{curr_sl:.2f}")

                if ltp >= curr_sl:
                    self._finalize_close(t, curr_sl, "SL_HIT" if curr_sl > entry else ("BE_EXIT" if curr_sl == entry else "TRAIL_SL"))
                    events.append(f"🔴 Closed {sym} SHORT @ ₹{curr_sl:.2f}")
                elif ltp <= float(t["target_2"]):
                    self._finalize_close(t, float(t["target_2"]), "TARGET_2")
                    events.append(f"🏆 Closed {sym} SHORT at Target 2 ₹{t['target_2']:.2f}")

        return events

    def close_manual(self, trade_id: int, exit_price: Optional[float] = None) -> Dict[str, Any]:
        trades = self.storage.get_paper_trades(status="OPEN")
        target = next((t for t in trades if t["id"] == trade_id), None)
        if not target:
            return {"ok": False, "error": f"Open paper trade #{trade_id} not found."}
        px = float(exit_price) if exit_price and exit_price > 0 else float(target["entry_price"])
        net = self._finalize_close(target, px, "MANUAL_PAPER_EXIT")
        return {"ok": True, "trade_id": trade_id, "exit_price": px, "net_pnl_inr": net}

    def _finalize_close(self, trade: Dict[str, Any], exit_price: float, note: str) -> float:
        entry = float(trade["entry_price"])
        qty = int(trade["qty"])
        charges = compute_nse_cash_intraday_charges(entry, exit_price, qty)["total"]
        gross = (exit_price - entry) * qty if trade["side"] == "LONG" else (entry - exit_price) * qty
        net = round(gross - charges, 2)
        self.storage.close_paper_trade(trade["id"], exit_price, net, note)

        if trade.get("signal_id"):
            risk_sh = max(0.05, abs(entry - float(trade["initial_sl"])))
            r_mult = round((exit_price - entry) / risk_sh if trade["side"] == "LONG" else (entry - exit_price) / risk_sh, 2)
            st = "WIN_T2" if r_mult >= 2.5 else ("WIN_T1" if r_mult >= 0.5 else "STOP_LOSS")
            self.storage.close_signal(trade["signal_id"], st, exit_price, r_mult, net)
        return net
