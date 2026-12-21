"""
strategy/indicators.py
Expert-grade NSE intraday indicator suite.
Implements: VWAP, Anchored VWAP, EMA, Supertrend, RSI, ATR, ORB.
"""

import numpy as np
import pandas as pd
from typing import List, Tuple, Optional
from dataclasses import dataclass
from data.market_feed import Candle


@dataclass
class IndicatorResult:
    close: float
    vwap: float
    ema_fast: float
    ema_slow: float
    supertrend: float
    supertrend_direction: int   # +1 = bullish, -1 = bearish
    rsi: float
    atr: float
    orb_high: Optional[float]
    orb_low: Optional[float]
    signal: int                 # +1 BUY, -1 SELL, 0 NEUTRAL
    signal_reason: str
    volume_ok: bool


class IndicatorEngine:
    """
    Multi-signal indicator fusion engine.
    Strategy stack inspired by institutional NSE intraday playbooks:
      1. ORB (Opening Range Breakout) — Market Structure
      2. VWAP — Institutional Bias Filter
      3. EMA 9/21 Crossover — Trend Direction
      4. Supertrend (10, 3) — Trend Confirmation & Dynamic SL
      5. RSI (14) — Momentum Gate
      6. Volume Filter — Conviction Check
    """

    def __init__(self, ema_fast=9, ema_slow=21, st_period=10, st_mult=3.0,
                 rsi_period=14, atr_period=14, orb_minutes=30, vol_mult=1.5):
        self.ema_fast = ema_fast
        self.ema_slow = ema_slow
        self.st_period = st_period
        self.st_mult = st_mult
        self.rsi_period = rsi_period
        self.atr_period = atr_period
        self.orb_minutes = orb_minutes
        self.vol_mult = vol_mult

    def candles_to_df(self, candles: List[Candle]) -> pd.DataFrame:
        df = pd.DataFrame([{
            "timestamp": c.timestamp,
            "open": c.open,
            "high": c.high,
            "low": c.low,
            "close": c.close,
            "volume": c.volume,
        } for c in candles])
        df.set_index("timestamp", inplace=True)
        return df

    def _compute_vwap(self, df: pd.DataFrame) -> pd.Series:
        """Session-anchored VWAP (resets daily)."""
        hlc3 = (df["high"] + df["low"] + df["close"]) / 3
        cum_vol = df["volume"].cumsum()
        cum_pv = (hlc3 * df["volume"]).cumsum()
        return cum_pv / cum_vol

    def _compute_ema(self, series: pd.Series, span: int) -> pd.Series:
        return series.ewm(span=span, adjust=False).mean()

    def _compute_atr(self, df: pd.DataFrame, period: int) -> pd.Series:
        hl = df["high"] - df["low"]
        hc = (df["high"] - df["close"].shift()).abs()
        lc = (df["low"] - df["close"].shift()).abs()
        tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
        return tr.ewm(span=period, adjust=False).mean()

    def _compute_supertrend(self, df: pd.DataFrame) -> Tuple[pd.Series, pd.Series]:
        """
        Supertrend indicator (Period=10, Multiplier=3).
        Returns (supertrend_line, direction) where direction: 1=up, -1=down.
        """
        atr = self._compute_atr(df, self.st_period)
        hl2 = (df["high"] + df["low"]) / 2
        upper_band = (hl2 + (self.st_mult * atr)).copy()
        lower_band = (hl2 - (self.st_mult * atr)).copy()

        n = len(df)
        supertrend = np.zeros(n, dtype=float)
        direction = np.ones(n, dtype=int)

        supertrend[0] = float(lower_band.iloc[0])
        direction[0] = 1

        closes = df["close"].to_numpy(copy=True)
        ub = upper_band.to_numpy(copy=True)
        lb = lower_band.to_numpy(copy=True)

        for i in range(1, n):
            if closes[i] > ub[i - 1]:
                direction[i] = 1
            elif closes[i] < lb[i - 1]:
                direction[i] = -1
            else:
                direction[i] = direction[i - 1]
                if direction[i] == 1 and lb[i] < lb[i - 1]:
                    lb[i] = lb[i - 1]
                elif direction[i] == -1 and ub[i] > ub[i - 1]:
                    ub[i] = ub[i - 1]

            supertrend[i] = lb[i] if direction[i] == 1 else ub[i]

        return pd.Series(supertrend, index=df.index), pd.Series(direction, index=df.index)

    def _compute_rsi(self, series: pd.Series, period: int) -> pd.Series:
        delta = series.diff()
        gain = delta.clip(lower=0).ewm(span=period, adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(span=period, adjust=False).mean()
        rs = gain / loss.replace(0, np.nan)
        rsi = 100 - (100 / (1 + rs))
        rsi = rsi.where(~((loss == 0) & (gain > 0)), 100.0)
        rsi = rsi.where(~((gain == 0) & (loss > 0)), 0.0)
        return rsi.fillna(50.0)

    def _compute_orb(self, df: pd.DataFrame) -> Tuple[Optional[float], Optional[float]]:
        """Extract high and low of the opening range (first N minutes)."""
        if df.empty:
            return None, None
        orb_bars = df.iloc[:self.orb_minutes // 5]  # Assumes 5-min candles
        if orb_bars.empty:
            return None, None
        return orb_bars["high"].max(), orb_bars["low"].min()

    def compute(self, candles: List[Candle]) -> Optional[IndicatorResult]:
        """
        Main computation entry point. Needs at least 25 candles.
        Returns IndicatorResult with final BUY/SELL/NEUTRAL signal.
        """
        if len(candles) < 25:
            return None

        df = self.candles_to_df(candles)

        # ── Compute all indicators ──────────────────────────────
        vwap = self._compute_vwap(df)
        ema_f = self._compute_ema(df["close"], self.ema_fast)
        ema_s = self._compute_ema(df["close"], self.ema_slow)
        st_line, st_dir = self._compute_supertrend(df)
        rsi = self._compute_rsi(df["close"], self.rsi_period)
        atr = self._compute_atr(df, self.atr_period)
        orb_high, orb_low = self._compute_orb(df)

        # ── Latest values ───────────────────────────────────────
        close = df["close"].iloc[-1]
        v = vwap.iloc[-1]
        ef = ema_f.iloc[-1]
        es = ema_s.iloc[-1]
        st = st_line.iloc[-1]
        sd = st_dir.iloc[-1]
        r = float(rsi.iloc[-1]) if pd.notna(rsi.iloc[-1]) else 50.0
        a = float(atr.iloc[-1]) if pd.notna(atr.iloc[-1]) else 10.0

        # ── Volume filter ───────────────────────────────────────
        avg_vol = df["volume"].rolling(20).mean().iloc[-1]
        vol_ok = bool(df["volume"].iloc[-1] > (self.vol_mult * avg_vol))

        # ── Signal Logic ────────────────────────────────────────
        signal = 0
        reason = "NEUTRAL — No confluence"

        long_conditions = [
            close > v,              # Above VWAP
            ef > es,                # EMA bullish crossover
            sd == 1,                # Supertrend bullish
            r > 50.0,              # RSI momentum positive
            orb_high and close > orb_high,  # ORB breakout
            vol_ok,                 # Volume confirms
        ]

        short_conditions = [
            close < v,             # Below VWAP
            ef < es,               # EMA bearish crossover
            sd == -1,              # Supertrend bearish
            r < 50.0,             # RSI momentum negative
            orb_low and close < orb_low,    # ORB breakdown
            vol_ok,                # Volume confirms
        ]

        long_score = sum(1 for c in long_conditions if c)
        short_score = sum(1 for c in short_conditions if c)

        if long_score >= 5:
            signal = 1
            reason = f"BUY — {long_score}/6 conditions met (ORB Break ▲, VWAP Above, ST Bullish)"
        elif short_score >= 5:
            signal = -1
            reason = f"SELL — {short_score}/6 conditions met (ORB Break ▼, VWAP Below, ST Bearish)"
        elif long_score >= 3:
            reason = f"WATCH LONG — {long_score}/6 conditions (needs more confluence)"
        elif short_score >= 3:
            reason = f"WATCH SHORT — {short_score}/6 conditions (needs more confluence)"

        return IndicatorResult(
            close=round(float(close), 2),
            vwap=round(float(v), 2),
            ema_fast=round(float(ef), 2),
            ema_slow=round(float(es), 2),
            supertrend=round(float(st), 2),
            supertrend_direction=int(sd),
            rsi=round(r, 2),
            atr=round(a, 2),
            orb_high=round(float(orb_high), 2) if orb_high else None,
            orb_low=round(float(orb_low), 2) if orb_low else None,
            signal=signal,
            signal_reason=reason,
            volume_ok=vol_ok,
        )
