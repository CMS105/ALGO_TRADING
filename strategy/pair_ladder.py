"""
strategy/pair_ladder.py
NSE Intraday Quant Pair Ladder Engine + Bayesian Shrinkage Residual Manager.
Directly adapted from the MoneyForWhiskas / RetroValix architecture.
"""

from dataclasses import dataclass, field
from typing import List, Tuple, Optional
from data.market_feed import BookLevel, OrderBook


@dataclass
class LadderRung:
    """Single order book rung evaluated by the Pair Ladder."""
    rung_num: int
    opp_price: float
    pair_cost: float
    lots_available: int
    lots_matched: int
    status: str  # "MATCHED" | "SKIPPED"


@dataclass
class PairExecution:
    """Result of a single pair ladder sweep."""
    matched_lots: int
    avg_ce_price: float
    avg_pe_price: float
    avg_pair_cost: float
    locked_profit_per_lot: float
    total_locked_profit: float
    residual_lots: int
    levels_swept: int
    rejected_levels: int
    rungs: List[LadderRung] = field(default_factory=list)


@dataclass
class ResidualDecision:
    residual_lots: int
    entry_premium: float
    shrunk_probability: float
    expected_value: float
    current_bid: float
    action: str           # HOLD | DUMP | FLAT
    action_color: str     # green | red | yellow
    reason: str


class PairLadderEngine:
    """
    The Quant Pair Ladder:
    Sweeps the opposite option book to build paired strangles
    below a combined premium cap. Each accepted pair is risk-free
    at expiry if Nifty moves outside the strangle.

    Formula from RetroValix:
        Q_pair = Σⱼ qⱼ × 1[c_open + c_opp,ⱼ < cap]
    """

    def __init__(self, lot_size: int = 25, max_pair_cap: float = 50.0,
                 min_locked_profit: float = 3.5, charges_per_lot: float = 9.0):
        self.lot_size = lot_size
        self.max_pair_cap = max_pair_cap
        self.min_locked_profit = min_locked_profit
        self.charges_per_lot = charges_per_lot

    def effective_cap(self) -> float:
        """Net cap after charges."""
        charge_in_premium = self.charges_per_lot / self.lot_size
        return self.max_pair_cap - charge_in_premium

    def sweep_ladder(
        self,
        c_open_premium: float,
        open_lots: int,
        opp_book: OrderBook,
    ) -> PairExecution:
        """
        Core pair ladder sweep algorithm.
        Walks the opposite book's asks, matching levels where:
            c_open + c_opp ≤ effective_cap (net of charges)
        """
        matched_lots = 0
        total_opp_cost = 0.0
        remaining_lots = open_lots
        levels_swept = 0
        rejected_levels = 0
        rungs: List[LadderRung] = []

        sorted_asks = sorted(opp_book.asks, key=lambda x: x.price)

        for idx, level in enumerate(sorted_asks, start=1):
            if remaining_lots == 0:
                break

            lots_available = level.quantity // self.lot_size
            if lots_available == 0:
                continue

            # ── Core pair ladder condition ──────────────────────
            pair_cost = c_open_premium + level.price

            if pair_cost <= self.effective_cap():
                lots_to_take = min(remaining_lots, lots_available)
                matched_lots += lots_to_take
                total_opp_cost += (lots_to_take * self.lot_size) * level.price
                remaining_lots -= lots_to_take
                levels_swept += 1
                rungs.append(LadderRung(
                    rung_num=idx,
                    opp_price=round(level.price, 2),
                    pair_cost=round(pair_cost, 2),
                    lots_available=lots_available,
                    lots_matched=lots_to_take,
                    status="MATCHED",
                ))
            else:
                rejected_levels += 1
                rungs.append(LadderRung(
                    rung_num=idx,
                    opp_price=round(level.price, 2),
                    pair_cost=round(pair_cost, 2),
                    lots_available=lots_available,
                    lots_matched=0,
                    status="SKIPPED",
                ))
                # Strict ladder: asks are sorted ascending, so stop here
                break

        avg_opp_price = (
            (total_opp_cost / (matched_lots * self.lot_size))
            if matched_lots > 0 else 0.0
        )
        avg_pair_cost = c_open_premium + avg_opp_price

        locked_profit_per_lot = max(0.0, (self.max_pair_cap - avg_pair_cost))
        total_locked = locked_profit_per_lot * matched_lots * self.lot_size

        return PairExecution(
            matched_lots=matched_lots,
            avg_ce_price=c_open_premium,
            avg_pe_price=round(avg_opp_price, 2),
            avg_pair_cost=round(avg_pair_cost, 2),
            locked_profit_per_lot=round(locked_profit_per_lot, 2),
            total_locked_profit=round(total_locked, 2),
            residual_lots=remaining_lots,
            levels_swept=levels_swept,
            rejected_levels=rejected_levels,
            rungs=rungs,
        )


class BayesianResidualManager:
    """
    Bayesian Shrinkage Probability Engine for residual directional exposure.

    Formula:
        p_shrunk = (W + k × p₀) / (N + k)

    Decides whether to hold unhedged residual lots through 2:30 PM
    gamma hour, or flatten immediately.
    """

    def __init__(self, k: float = 15.0, base_trend_prob: float = 0.35,
                 gamma_expansion_multiple: float = 2.5):
        self.k = k
        self.base_trend_prob = base_trend_prob
        self.gamma_multiple = gamma_expansion_multiple

    def compute_shrinkage(
        self,
        trending_sessions: int,
        total_sessions: int,
    ) -> float:
        """
        Shrinks recent win-rate toward the long-run base rate.
        Prevents overreacting to a hot streak of 3-4 trending days.
        """
        if total_sessions <= 0:
            return self.base_trend_prob
        return (trending_sessions + self.k * self.base_trend_prob) / (total_sessions + self.k)

    def evaluate(
        self,
        residual_lots: int,
        entry_premium: float,
        current_bid: float,
        trending_sessions: int = 5,
        total_sessions: int = 10,
        lot_size: int = 25,
        charges_per_lot: float = 9.0,
    ) -> ResidualDecision:
        """
        Full residual decision logic.
        Returns HOLD / DUMP / FLAT with reasoning.
        """
        if residual_lots <= 0:
            return ResidualDecision(
                residual_lots=0, entry_premium=entry_premium,
                shrunk_probability=0.0, expected_value=0.0,
                current_bid=current_bid, action="FLAT",
                action_color="cyan", reason="No residual exposure — fully hedged."
            )

        p = self.compute_shrinkage(trending_sessions, total_sessions)

        # Expected value: gamma payoff if trend, near-zero if decay
        ev_if_trend = self.gamma_multiple * entry_premium
        ev_if_decay = 0.05
        ev = (p * ev_if_trend) + ((1 - p) * ev_if_decay)

        # Net recoverable from market right now
        charge_per_unit = charges_per_lot / lot_size
        net_bid = max(0.0, current_bid - charge_per_unit)

        # Hold if EV > market bid by a meaningful margin (25% edge)
        edge_hurdle = net_bid * 1.25

        if ev > edge_hurdle:
            action, color, reason = (
                "HOLD",
                "green",
                f"Positive EV ₹{ev:.2f} > Bid ₹{net_bid:.2f} | Trend prob {p*100:.1f}%"
            )
        else:
            action, color, reason = (
                "DUMP",
                "red",
                f"Theta decay dominant. EV ₹{ev:.2f} ≤ Bid ₹{net_bid:.2f} | Flatten now!"
            )

        return ResidualDecision(
            residual_lots=residual_lots,
            entry_premium=entry_premium,
            shrunk_probability=round(p, 4),
            expected_value=round(ev, 2),
            current_bid=current_bid,
            action=action,
            action_color=color,
            reason=reason,
        )
