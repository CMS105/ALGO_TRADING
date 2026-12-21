"""
agents/aiml_agent.py — Real Walk-Forward 5m AI/ML & Statistical Pattern Predictor.
Trains an L2-regularized logistic/ridge model purely out-of-sample on live trailing 5m bars
to estimate directional rally probability, volatility squeeze breakouts, and feature drivers.
"""

from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd

from agents.base import BaseAgent
from core.models import AgentResult
from core.storage import AssistantStorage


def _rsi_series(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0).rolling(period, min_periods=1).mean()
    loss = (-delta.clip(upper=0.0)).rolling(period, min_periods=1).mean()
    rs = gain / loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi = rsi.where(~((loss == 0.0) & (gain > 0.0)), 100.0)
    rsi = rsi.where(~((gain == 0.0) & (loss > 0.0)), 0.0)
    return rsi.fillna(50.0)


def _atr_series(df: pd.DataFrame, period: int = 14) -> pd.Series:
    hi = df["High"].astype(float)
    lo = df["Low"].astype(float)
    cl = df["Close"].astype(float)
    prev_c = cl.shift(1).fillna(cl)
    tr = pd.concat([(hi - lo), (hi - prev_c).abs(), (lo - prev_c).abs()], axis=1).max(axis=1)
    return tr.rolling(period, min_periods=1).mean().replace(0.0, np.nan).ffill().fillna(1.0)


class AimlPredictorAgent(BaseAgent):
    agent_name = "aiml_agent"

    def __init__(self, storage: Optional[AssistantStorage] = None):
        super().__init__(storage=storage)

    def predict_5m(self, symbol: str, df_5m: pd.DataFrame) -> AgentResult:
        if df_5m is None or df_5m.empty or len(df_5m) < 28:
            return self.build_result(
                symbol=symbol,
                confidence=50,
                bias="NEUTRAL",
                summary=f"{symbol} AI/ML waiting for >=28 5m bars.",
                reasons=["Insufficient 5-min history for walk-forward ML calibration."],
                data={
                    "ml_bull_prob": 50.0,
                    "ml_bear_prob": 50.0,
                    "ml_direction": "NEUTRAL",
                    "val_accuracy_pct": None,
                    "expected_15m_pct": 0.0,
                    "regime": "WARMING_UP",
                    "top_drivers": [],
                    "bars_trained": 0,
                },
            )

        df = df_5m.copy()
        c = df["Close"].astype(float)
        o = df["Open"].astype(float)
        h = df["High"].astype(float)
        l = df["Low"].astype(float)
        v = df["Volume"].astype(float).clip(lower=0.0)
        if not np.isfinite(c.to_numpy(dtype=float)).all() or (c <= 0).any():
            return self.build_result(
                symbol=symbol,
                confidence=50,
                bias="NEUTRAL",
                summary=f"{symbol} AI/ML skipped: non-positive or non-finite Close bars.",
                reasons=["Invalid Close price values in 5m bars."],
                data={
                    "ml_bull_prob": 50.0,
                    "ml_bear_prob": 50.0,
                    "ml_direction": "NEUTRAL",
                    "wf_accuracy": None,
                    "regime": "INVALID_DATA",
                    "top_features": [],
                    "feature_weights": {},
                },
            )

        atr14 = _atr_series(df, 14)
        atr5 = _atr_series(df, 5)
        atr20 = _atr_series(df, 20)
        ema9 = c.ewm(span=9, adjust=False).mean()
        ema21 = c.ewm(span=21, adjust=False).mean()
        vwap = ((h + l + c) / 3.0 * v).rolling(40, min_periods=1).sum() / v.rolling(40, min_periods=1).sum().replace(0.0, np.nan)
        vwap = vwap.fillna(c)
        rsi14 = _rsi_series(c, 14)
        vol_ma = v.rolling(20, min_periods=1).mean().replace(0.0, np.nan).fillna(1.0)

        f_vwap = ((c - vwap) / atr14).clip(-3.5, 3.5)
        f_ema = ((ema9 - ema21) / atr14).clip(-3.5, 3.5)
        f_rsi = ((rsi14 - 50.0) / 25.0).clip(-2.0, 2.0)
        f_mom3 = ((c - c.shift(3).fillna(c)) / atr14).clip(-3.5, 3.5)
        f_mom6 = ((c - c.shift(6).fillna(c)) / atr14).clip(-3.5, 3.5)
        f_volz = ((v / vol_ma) - 1.0).clip(-1.5, 4.0)
        candle_span = (h - l).replace(0.0, np.nan).fillna(atr14)
        f_body = ((c - o) / candle_span).clip(-1.0, 1.0)
        f_sqz = ((atr5 / atr20) - 1.0).clip(-0.6, 1.8)

        feature_names = ["VWAP_Z", "EMA9_21", "RSI_Mom", "Mom_15m", "Mom_30m", "RelVol_Z", "CandleBody", "VolExpand"]
        X_all = np.column_stack([
            f_vwap.values,
            f_ema.values,
            f_rsi.values,
            f_mom3.values,
            f_mom6.values,
            f_volz.values,
            f_body.values,
            f_sqz.values,
        ])
        X_all = np.nan_to_num(X_all, nan=0.0, posinf=2.0, neginf=-2.0)

        # Predict 3-bar forward 5m return (next ~15 min move) cleanly without future leakage
        horizon = 3
        c_safe = c.replace(0.0, np.nan)
        fut_ret = ((c.shift(-horizon) - c_safe) / c_safe).values
        valid_end = len(c) - horizon
        X_hist = X_all[:valid_end]
        y_ret = fut_ret[:valid_end]

        val_acc: Optional[float] = None
        w = np.array([0.45, 0.55, 0.25, 0.40, 0.25, 0.35, 0.40, 0.30], dtype=float)
        bias_w = 0.0

        if len(X_hist) >= 24:
            split = max(16, int(len(X_hist) * 0.8))
            X_tr, y_tr_raw = X_hist[:split], y_ret[:split]
            X_va, y_va_raw = X_hist[split:], y_ret[split:]

            y_tr = np.where(np.nan_to_num(y_tr_raw) > 0.0, 1.0, -1.0)
            # Ridge closed-form solution (L2 lambda = 8.0) + bias column
            X_tr_b = np.column_stack([X_tr, np.ones(len(X_tr))])
            lam = 8.0
            reg = lam * np.eye(X_tr_b.shape[1])
            reg[-1, -1] = 1e-6
            try:
                theta = np.linalg.solve(X_tr_b.T @ X_tr_b + reg, X_tr_b.T @ y_tr)
                w, bias_w = theta[:-1], float(theta[-1])
            except Exception:
                pass

            if len(X_va) >= 4:
                preds_va = (X_va @ w + bias_w) > 0.0
                actual_va = np.nan_to_num(y_va_raw) > 0.0
                val_acc = round(float(np.mean(preds_va == actual_va) * 100.0), 1)

            # Final refit on all resolved history up to -horizon
            y_all_tr = np.where(np.nan_to_num(y_ret) > 0.0, 1.0, -1.0)
            X_all_b = np.column_stack([X_hist, np.ones(len(X_hist))])
            reg = 8.0 * np.eye(X_all_b.shape[1])
            reg[-1, -1] = 1e-6
            try:
                theta_full = np.linalg.solve(X_all_b.T @ X_all_b + reg, X_all_b.T @ y_all_tr)
                w, bias_w = theta_full[:-1], float(theta_full[-1])
            except Exception:
                pass

        x_live = X_all[-1]
        raw_margin = float(np.dot(x_live, w) + bias_w)
        # Sigmoid calibration scaled cleanly to probability (15% .. 88%)
        bull_prob = round(float(100.0 / (1.0 + np.exp(-np.clip(raw_margin * 1.45, -2.5, 2.5)))), 1)
        bull_prob = min(90.0, max(10.0, bull_prob))
        bear_prob = round(100.0 - bull_prob, 1)

        if bull_prob >= 56.0:
            ml_dir = "LONG"
            conf = int(min(94, bull_prob))
        elif bear_prob >= 56.0:
            ml_dir = "SHORT"
            conf = int(min(94, bear_prob))
        else:
            ml_dir = "NEUTRAL"
            conf = 52

        sqz_val = float(x_live[7])
        vol_val = float(x_live[5])
        if sqz_val > 0.25 and vol_val > 0.4:
            regime = "VOL_EXPANSION_BREAKOUT"
        elif abs(float(x_live[1])) >= 0.7:
            regime = "TREND_CONTINUATION"
        elif sqz_val < -0.18:
            regime = "VOLATILITY_SQUEEZE"
        else:
            regime = "RANGE_MEAN_REVERT"

        last_atr = float(atr14.iloc[-1])
        last_ltp = float(c.iloc[-1])
        atr_pct = (last_atr / max(0.01, last_ltp)) * 100.0
        exp_15m_pct = round(max(0.25, atr_pct * (1.25 + max(0.0, vol_val) * 0.35)), 2)

        contribs = [(feature_names[i], float(x_live[i] * w[i]), float(x_live[i])) for i in range(len(feature_names))]
        contribs.sort(key=lambda t: abs(t[1]), reverse=True)
        top_drivers = [f"{name} ({val:+.2f})" for name, _, val in contribs[:3]]

        summary = (
            f"{symbol} 5m AI/ML={ml_dir} {max(bull_prob, bear_prob):.1f}% | "
            f"Regime={regime} | WF Acc={val_acc if val_acc is not None else '—'}%"
        )
        reasons = [
            f"5m Walk-Forward ML Prob: LONG {bull_prob}% / SHORT {bear_prob}% (trained on {len(X_hist)} bars, val acc {val_acc if val_acc is not None else '—'}%).",
            f"Volatility Regime: {regime} · Expected 15m swing ~±{exp_15m_pct:.2f}% · Drivers: {', '.join(top_drivers)}",
        ]

        return self.build_result(
            symbol=symbol,
            confidence=conf,
            bias="BULLISH" if ml_dir == "LONG" else ("BEARISH" if ml_dir == "SHORT" else "NEUTRAL"),
            summary=summary,
            reasons=reasons,
            data={
                "ml_bull_prob": bull_prob,
                "ml_bear_prob": bear_prob,
                "ml_direction": ml_dir,
                "val_accuracy_pct": val_acc,
                "expected_15m_pct": exp_15m_pct,
                "regime": regime,
                "top_drivers": top_drivers,
                "bars_trained": len(X_hist),
            },
        )
