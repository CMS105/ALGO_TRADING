"""
agents/risk_agent.py — Agent 6: Risk & Compliance Veto Gatekeeper (Cash Segment ONLY, NO F&O).
Holds absolute VETO power over all trade signals.
Enforces:
  - Max 1% capital risk per trade
  - Max 3 trades per day
  - Daily loss cap (2-3%) -> locks all trading
  - Anti-chasing guard (veto if price already moved > 2.5 ATR from trigger)
  - Market window guard (block 09:15-09:20 first 5 min & after 14:45 IST; force exit alert at 15:10 IST)
  - Full Indian NSE Cash Intraday Brokerage + STT + Exchange + SEBI + Stamp + GST math;
    veto if total transaction cost > 10% of expected profit
  - Trailing stop rule generation (Move SL to cost at 1R, trail by 1.5x ATR)
"""

import datetime
from typing import Dict, List, Optional

from agents.base import BaseAgent
from config import settings
from core.market_calendar import default_market_calendar
from core.models import AgentResult, RiskVerdict
from core.storage import AssistantStorage, IST


def compute_nse_cash_intraday_charges(entry_price: float, exit_price: float, qty: int, exchange: str = "NSE") -> Dict[str, float]:
    """Exact NSE/BSE Equity Intraday (MIS) statutory & brokerage charge estimator."""
    ex = "BSE" if str(exchange or "NSE").strip().upper() == "BSE" else "NSE"
    buy_val = entry_price * qty
    sell_val = exit_price * qty
    turnover = buy_val + sell_val

    # Discount broker equity intraday brokerage: min(₹20, 0.03%) per executed order leg
    brok_buy = min(20.0, buy_val * 0.0003)
    brok_sell = min(20.0, sell_val * 0.0003)
    brokerage = brok_buy + brok_sell

    stt = round(sell_val * 0.00025, 2)               # 0.025% STT on sell side for equity intraday
    exch_rate = 0.0000375 if ex == "BSE" else 0.0000297
    ipft_rate = 0.0 if ex == "BSE" else 0.000001
    exch_txn = round(turnover * exch_rate, 2)        # NSE/BSE Cash txn charge
    sebi = round(turnover * 0.000001, 2)             # ₹10 per crore
    ipft = round(turnover * ipft_rate, 2)            # NSE IPFT (₹0 on BSE)
    stamp = round(buy_val * 0.00003, 2)              # 0.003% stamp duty on buy leg
    gst = round(0.18 * (brokerage + exch_txn + sebi), 2)

    total = round(brokerage + stt + exch_txn + sebi + ipft + stamp + gst, 2)
    return {
        "brokerage": round(brokerage, 2),
        "stt": stt,
        "exchange_sebi_ipft": round(exch_txn + sebi + ipft, 2),
        "stamp": stamp,
        "gst": gst,
        "total": total,
    }


class RiskAgent(BaseAgent):
    agent_name = "risk_agent"

    def __init__(self, storage: Optional[AssistantStorage] = None):
        super().__init__(storage=storage)

    def evaluate_trade(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        stop_loss: float,
        target_1: float,
        atr: float,
        trigger_price: Optional[float] = None,
        capital_inr: Optional[float] = None,
        trades_today: int = 0,
        daily_pnl_inr: float = 0.0,
        now_ist: Optional[datetime.datetime] = None,
        enforce_time_rules: bool = True,
        requested_qty: Optional[int] = None,
        exchange: str = "NSE",
    ) -> AgentResult:
        ex = "BSE" if str(exchange or "NSE").strip().upper() == "BSE" else "NSE"
        cap = capital_inr or getattr(self, "capital_inr", None) or settings.trading.CAPITAL_INR
        max_risk_pct = min(1.0, settings.trading.MAX_RISK_PER_TRADE_PCT)
        loss_cap_pct = settings.trading.DAILY_LOSS_CAP_PCT
        max_trades = settings.trading.MAX_TRADES_PER_DAY
        dt_now = now_ist or datetime.datetime.now(IST)
        hhmm = dt_now.strftime("%H:%M")

        vetoes: List[str] = []
        warnings: List[str] = []

        # 1. Daily Loss Cap Lock (2-3% of capital)
        loss_cap_inr = -(cap * (loss_cap_pct / 100.0))
        daily_locked = daily_pnl_inr <= loss_cap_inr
        if daily_locked:
            vetoes.append(
                f"DAILY LOSS CAP HIT (P&L ₹{daily_pnl_inr:,.2f} <= cap ₹{loss_cap_inr:,.2f}). Trading locked."
            )

        # 2. Max Trades Per Day Guard (3/day)
        if trades_today >= max_trades:
            vetoes.append(f"MAX TRADES/DAY REACHED ({trades_today}/{max_trades}).")

        # 3. Intraday Time Window Rules (IST via central market calendar)
        cal_st = default_market_calendar.evaluate_exchange(ex, now=dt_now)
        cal_hhmm = cal_st["hhmm"]
        win_status = cal_st["session"]["window_status"]
        force_exit_alert = cal_st["is_open"] and win_status == "FORCE_EXIT_1510"
        if force_exit_alert:
            warnings.append(f"FORCE EXIT ALERT ({cal_hhmm} IST >= {cal_st['session']['force_exit_time']} IST): square off all open intraday positions.")

        if enforce_time_rules:
            if cal_st["status"] == "UNKNOWN":
                vetoes.append(
                    f"MARKET STATUS UNAVAILABLE ({cal_st.get('error') or 'calendar unverified'}): trading rules suspended."
                )
            elif win_status == "OPENING_5M_BLOCK":
                vetoes.append(f"OPENING VOLATILITY BLOCK ({cal_hhmm} IST < {cal_st['session']['opening_block_end']} IST opening 5m guard).")
            elif win_status in ("POST_1445_BLOCK", "FORCE_EXIT_1510"):
                vetoes.append(f"LATE ENTRY BLOCK ({cal_hhmm} IST >= {cal_st['session']['no_new_entry_after']} IST cut-off).")
            elif not cal_st["is_open"]:
                warnings.append(f"{cal_st['status_label']} ({cal_hhmm} IST): paper-preview mode; orders queued/paper only.")

        # 4. Anti-Chasing Guard (price already moved > 2.5 ATR from trigger)
        trig = trigger_price if trigger_price and trigger_price > 0 else entry_price
        if atr > 0:
            chase_dist = abs(entry_price - trig)
            if chase_dist > settings.trading.MAX_CHASE_ATR * atr:
                vetoes.append(
                    f"ANTI-CHASING VETO: Moved ₹{chase_dist:.2f} ({chase_dist/atr:.1f} ATR) > {settings.trading.MAX_CHASE_ATR} ATR from trigger ₹{trig:.2f}."
                )

        # 5. Stop Distance & Cash Share Position Sizing (1% risk limit)
        risk_per_share = abs(entry_price - stop_loss)
        reward_per_share = abs(target_1 - entry_price)
        risk_budget = cap * (max_risk_pct / 100.0)

        if risk_per_share <= 0.05 or reward_per_share <= 0.05:
            vetoes.append("Invalid Entry/SL/Target geometry (risk or reward too small).")
            qty = 0
        else:
            qty_risk = int(risk_budget // risk_per_share)
            qty_cash = int(cap // max(1.0, entry_price))
            max_safe_qty = min(qty_risk, qty_cash)
            if requested_qty is not None and requested_qty > 0:
                if requested_qty > max_safe_qty:
                    req_risk = round(requested_qty * risk_per_share, 2)
                    risk_pct_lbl = "1%" if abs(max_risk_pct - 1.0) < 1e-9 else f"{max_risk_pct:g}%"
                    vetoes.append(
                        f"{risk_pct_lbl} RISK CAP VETO: Requested {requested_qty} sh risks ₹{req_risk:,.2f} (> ₹{risk_budget:,.0f} cap); max allowed = {max_safe_qty} sh."
                    )
                qty = int(requested_qty)
            else:
                qty = max_safe_qty
            if max_safe_qty < 1 or qty < 1:
                vetoes.append(
                    f"1% risk budget ₹{risk_budget:.0f} insufficient for ₹{risk_per_share:.2f}/share SL distance."
                )

        # 6. Transaction Costs Check (Brokerage + Taxes must be <= 10% of expected profit)
        if qty >= 1:
            exit_est = target_1
            charges = compute_nse_cash_intraday_charges(entry_price, exit_est, qty, exchange=ex)["total"]
            expected_gross = reward_per_share * qty
            cost_pct = (charges / max(0.01, expected_gross)) * 100.0
            if cost_pct > settings.trading.MAX_COST_PCT_OF_PROFIT:
                vetoes.append(
                    f"TRANSACTION COST VETO: Charges ₹{charges:.2f} are {cost_pct:.1f}% of expected profit ₹{expected_gross:.2f} (> 10%)."
                )
        else:
            charges = 0.0
            expected_gross = 0.0
            cost_pct = 0.0

        trailing_rules = [
            f"1R Rule: Move SL from ₹{stop_loss:.2f} to breakeven cost (₹{entry_price:.2f}) once unrealized gain reaches +₹{risk_per_share:.2f}/sh.",
            f"ATR Trail: After 1R or T1 (₹{target_1:.2f}), trail stop by 1.5x ATR (₹{max(0.5, 1.5 * atr):.2f}).",
            "Hard Time Exit: Exit any remaining cash shares at 15:10 IST before broker auto square-off.",
        ]

        approved = len(vetoes) == 0
        conf = 92 if approved else max(5, 35 - len(vetoes) * 12)

        verdict = RiskVerdict(
            approved=approved,
            confidence=conf,
            veto_reasons=vetoes,
            warnings=warnings,
            position_size_shares=qty,
            risk_amount_inr=round(qty * risk_per_share, 2),
            estimated_brokerage_taxes=round(charges, 2),
            expected_profit_inr=round(expected_gross, 2),
            cost_pct_of_profit=round(cost_pct, 2),
            trailing_rules=trailing_rules,
            force_exit_alert=force_exit_alert,
            daily_locked=daily_locked,
        )

        reasons = vetoes if vetoes else [
            f"Risk APPROVED: Qty={qty} shares, Max Risk ₹{verdict.risk_amount_inr:.2f} (<=1% cap), Charges ₹{charges:.2f} ({cost_pct:.1f}% of target profit).",
            *warnings,
        ]

        return self.build_result(
            symbol=symbol,
            confidence=conf,
            bias="APPROVED" if approved else "VETOED",
            summary=f"{symbol} Risk={'APPROVED' if approved else 'VETOED'} | Qty={qty}, Cost={cost_pct:.1f}%",
            reasons=reasons,
            data=verdict.to_dict(),
        )
