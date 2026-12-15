"""
core/rl/reward.py — Configurable, risk-adjusted RL reward function for Indian cash equities.

Mathematical definition of episode/step reward:
  Let R_realized = net_pnl_inr / max(1.0, initial_risk_inr),
      F_ratio    = transaction_costs_inr / max(1.0, initial_risk_inr),
      DD_excess  = max(0.0, abs(mae_r) - 1.0) + drawdown_increment_pct * dd_weight.

  R_total = R_pnl_adj - P_cost - P_drawdown - P_turnover - P_risk_violation + R_no_trade

Where:
  - R_pnl_adj: concave above +2R (`2.0 + 0.5 * min(1.5, R_realized - 2.0)`) and scaled downside
    loss so high-risk lucky outliers are bounded while honest losses stay strictly negative.
  - P_cost: cost friction drag relative to risk budget (in addition to net P&L already deducting costs).
  - P_drawdown: penalizes adverse excursion past planned 1R stop and portfolio equity drawdown.
  - P_turnover: penalizes repeated churn above `turnover_free_trades_per_day`.
  - P_risk_violation: heavy penalty when risk limits, stop bounds, or cash-short constraints are breached.
  - R_no_trade: 0.0 when correctly skipping flat/unfavorable setups; mild negative only when
    an unblocked high-R move was skipped under normal liquidity.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class RewardConfig:
    pnl_scale: float = 1.0
    cost_penalty_weight: float = 0.08
    adverse_mae_weight: float = 0.35
    drawdown_pct_weight: float = 0.12
    turnover_penalty_per_extra_trade: float = 0.05
    turnover_free_trades_per_day: int = 2
    risk_violation_penalty: float = 1.50
    hold_step_reward_scale: float = 0.02
    missed_opportunity_penalty: float = 0.02
    max_positive_r_cap: float = 3.5
    max_negative_r_cap: float = 3.0


@dataclass
class RewardBreakdown:
    pnl_r_component: float = 0.0
    cost_penalty: float = 0.0
    drawdown_penalty: float = 0.0
    turnover_penalty: float = 0.0
    risk_violation_penalty: float = 0.0
    no_trade_component: float = 0.0
    step_shaping_component: float = 0.0
    strategy_quality_component: float = 0.0
    regime_alignment_component: float = 0.0
    is_hypothetical_simulation: bool = True
    final_reward: float = 0.0
    metadata: Dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_trade_reward(
    action: str,
    net_pnl_inr: float = 0.0,
    gross_pnl_inr: float = 0.0,
    initial_risk_inr: float = 1000.0,
    transaction_costs_inr: float = 0.0,
    mae_r: float = 0.0,
    mfe_r: float = 0.0,
    drawdown_increment_pct: float = 0.0,
    trades_today: int = 0,
    risk_violation: bool = False,
    unrealized_r_delta: float = 0.0,
    skipped_favorable_r: float = 0.0,
    regime_aligned: Optional[bool] = None,
    candidate_rr: float = 0.0,
    is_hypothetical_simulation: bool = True,
    config: RewardConfig = RewardConfig(),
) -> RewardBreakdown:
    """
    Compute deterministic reward components using strictly completed outcome metrics
    available after decision execution (never future predictions).
    """
    act = str(action or "NO_TRADE").upper().strip()
    risk_denom = max(1.0, float(initial_risk_inr))

    pnl_comp = 0.0
    cost_pen = 0.0
    dd_pen = 0.0
    turn_pen = 0.0
    viol_pen = config.risk_violation_penalty if risk_violation else 0.0
    no_trade_comp = 0.0
    hold_comp = 0.0

    if act == "NO_TRADE":
        # Do not punish avoiding poor or flat setups; tiny mild opportunity cost only on large clean missed moves
        if skipped_favorable_r >= 2.0 and not risk_violation:
            no_trade_comp = -float(config.missed_opportunity_penalty)
        elif risk_violation:
            # Avoiding a risk-violating trade is neutral, not penalized
            viol_pen = 0.0
            no_trade_comp = 0.0
        final = round(no_trade_comp - viol_pen, 4)
        return RewardBreakdown(
            no_trade_component=round(no_trade_comp, 4),
            risk_violation_penalty=round(-viol_pen, 4),
            final_reward=final,
            metadata={"realized_r": 0.0, "cost_ratio_r": 0.0, "gross_pnl_inr": 0.0, "net_pnl_inr": 0.0},
        )

    if act == "HOLD":
        # Small non-terminal step signal strictly reflecting change in unrealized R since prior bar
        hold_comp = float(config.hold_step_reward_scale) * float(max(-1.0, min(1.0, unrealized_r_delta)))
        dd_pen = float(config.drawdown_pct_weight) * max(0.0, float(drawdown_increment_pct))
        final = round(hold_comp - dd_pen - viol_pen, 4)
        return RewardBreakdown(
            step_shaping_component=round(hold_comp, 4),
            drawdown_penalty=round(-dd_pen, 4),
            risk_violation_penalty=round(-viol_pen, 4),
            final_reward=final,
            metadata={"unrealized_r_delta": round(float(unrealized_r_delta), 4)},
        )

    # Terminal outcome reward for LONG / SHORT / EXIT completion
    realized_r = float(net_pnl_inr) / risk_denom
    if realized_r >= 0:
        bounded_r = min(2.0, realized_r) + 0.5 * max(0.0, min(config.max_positive_r_cap, realized_r) - 2.0)
        if risk_violation:
            # A profitable trade that violated risk limits must not receive high positive reward
            bounded_r = min(0.0, bounded_r)
        pnl_comp = float(config.pnl_scale) * bounded_r
    else:
        pnl_comp = float(config.pnl_scale) * max(-config.max_negative_r_cap, realized_r)

    cost_ratio = max(0.0, float(transaction_costs_inr)) / risk_denom
    friction_drag_pen = 0.04 * min(1.5, cost_ratio) if (cost_ratio >= 0.35 and realized_r <= 0.15) else 0.0
    cost_pen = float(config.cost_penalty_weight) * min(2.0, cost_ratio) + friction_drag_pen

    excess_mae = max(0.0, abs(float(mae_r)) - 1.0)
    sl_slip_pen = 0.08 * min(1.5, abs(realized_r) - 1.0) if realized_r < -1.05 else 0.0
    giveback_pen = (
        0.06 * min(1.5, float(mfe_r) - max(0.0, realized_r))
        if (float(mfe_r) >= 1.0 and realized_r < (0.45 * float(mfe_r)))
        else 0.0
    )
    dd_pen = (
        float(config.adverse_mae_weight) * min(2.0, excess_mae)
        + float(config.drawdown_pct_weight) * max(0.0, float(drawdown_increment_pct))
        + sl_slip_pen
        + giveback_pen
    )

    extra_trades = max(0, int(trades_today) - int(config.turnover_free_trades_per_day))
    turn_pen = float(config.turnover_penalty_per_extra_trade) * extra_trades

    strat_q_comp = 0.03 if (float(candidate_rr) >= 2.0 and not risk_violation) else 0.0
    reg_comp = (
        0.04
        if regime_aligned is True
        else ((-0.08 if realized_r < 0 else -0.05) if regime_aligned is False else 0.0)
    )

    final = round(pnl_comp - cost_pen - dd_pen - turn_pen - viol_pen + strat_q_comp + reg_comp, 4)
    return RewardBreakdown(
        pnl_r_component=round(pnl_comp, 4),
        cost_penalty=round(-cost_pen, 4),
        drawdown_penalty=round(-dd_pen, 4),
        turnover_penalty=round(-turn_pen, 4),
        risk_violation_penalty=round(-viol_pen, 4),
        strategy_quality_component=round(strat_q_comp, 4),
        regime_alignment_component=round(reg_comp, 4),
        is_hypothetical_simulation=bool(is_hypothetical_simulation),
        final_reward=final,
        metadata={
            "realized_r": round(realized_r, 4),
            "cost_ratio_r": round(cost_ratio, 4),
            "mae_r": round(float(mae_r), 4),
            "mfe_r": round(float(mfe_r), 4),
            "gross_pnl_inr": round(float(gross_pnl_inr), 2),
            "net_pnl_inr": round(float(net_pnl_inr), 2),
            "hypothetical_simulation": 1.0 if is_hypothetical_simulation else 0.0,
        },
    )
