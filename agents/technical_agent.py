"""
agents/technical_agent.py — Agent 3: Multi-Timeframe Technical Engine (5m & 15m).
Computes: VWAP, EMA 9/21/50, RSI(14), MACD, Supertrend, ATR(14), Bollinger Bands,
Relative Volume + Volume Profile (POC/VAH/VAL), Opening Range (first 15 min H/L),
Classic Pivots + CPR, and Previous Day High/Low (PDH/PDL).
"""

from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

from adapters.base import MarketDataAdapter
from agents.base import BaseAgent
from agents.ma_phase_agent import evaluate_stock_ma_phase_signal
from core.models import AgentResult
from core.storage import AssistantStorage


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0).ewm(alpha=1.0 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / period, adjust=False).mean()
    rs = gain / loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi = rsi.where(~((loss == 0.0) & (gain > 0.0)), 100.0)
    rsi = rsi.where(~((gain == 0.0) & (loss > 0.0)), 0.0)
    return rsi.fillna(50.0)


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df["High"], df["Low"], df["Close"]
    prev_c = close.shift(1)
    tr = pd.concat([(high - low), (high - prev_c).abs(), (low - prev_c).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()


def _supertrend(df: pd.DataFrame, period: int = 10, mult: float = 3.0) -> Tuple[pd.Series, pd.Series]:
    atr = _atr(df, period)
    hl2 = (df["High"] + df["Low"]) / 2.0
    upper = hl2 + mult * atr
    lower = hl2 - mult * atr

    st = np.zeros(len(df))
    direction = np.ones(len(df), dtype=int)
    f_upper = upper.values.copy()
    f_lower = lower.values.copy()
    close = df["Close"].values

    for i in range(1, len(df)):
        if close[i - 1] <= f_upper[i - 1]:
            f_upper[i] = min(f_upper[i], f_upper[i - 1])
        if close[i - 1] >= f_lower[i - 1]:
            f_lower[i] = max(f_lower[i], f_lower[i - 1])

        if direction[i - 1] == 1:
            if close[i] < f_lower[i]:
                direction[i] = -1
                st[i] = f_upper[i]
            else:
                direction[i] = 1
                st[i] = f_lower[i]
        else:
            if close[i] > f_upper[i]:
                direction[i] = 1
                st[i] = f_lower[i]
            else:
                direction[i] = -1
                st[i] = f_upper[i]

    st[0] = f_lower[0]
    return pd.Series(st, index=df.index), pd.Series(direction, index=df.index)


def _session_vwap(df: pd.DataFrame) -> pd.Series:
    tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
    vol = df["Volume"].clip(lower=1.0)
    dates = df.index.date
    df_tmp = pd.DataFrame({"pv": tp * vol, "v": vol, "d": dates}, index=df.index)
    cum_pv = df_tmp.groupby("d")["pv"].cumsum()
    cum_v = df_tmp.groupby("d")["v"].cumsum()
    return cum_pv / cum_v.replace(0.0, 1.0)


def compute_volume_profile(df: pd.DataFrame, bins: int = 16) -> Dict[str, Any]:
    if df.empty or len(df) < 5:
        return {"poc": 0.0, "vah": 0.0, "val": 0.0, "bins": []}
    lo = float(df["Low"].min())
    hi = float(df["High"].max())
    if hi <= lo:
        return {"poc": round(lo, 2), "vah": round(hi, 2), "val": round(lo, 2), "bins": []}

    edges = np.linspace(lo, hi, bins + 1)
    vols = np.zeros(bins)
    tp = ((df["High"] + df["Low"] + df["Close"]) / 3.0).values
    v = df["Volume"].values
    for p, q in zip(tp, v):
        idx = min(bins - 1, max(0, int((p - lo) / (hi - lo) * bins)))
        vols[idx] += float(q)

    poc_idx = int(np.argmax(vols))
    poc_price = round(float((edges[poc_idx] + edges[poc_idx + 1]) / 2.0), 2)

    total_v = float(vols.sum()) or 1.0
    target_v = total_v * 0.70
    acc = vols[poc_idx]
    l_idx, r_idx = poc_idx, poc_idx
    while acc < target_v and (l_idx > 0 or r_idx < bins - 1):
        left_v = vols[l_idx - 1] if l_idx > 0 else -1
        right_v = vols[r_idx + 1] if r_idx < bins - 1 else -1
        if right_v >= left_v and r_idx < bins - 1:
            r_idx += 1
            acc += vols[r_idx]
        elif l_idx > 0:
            l_idx -= 1
            acc += vols[l_idx]
        else:
            break

    max_bin = float(vols.max()) or 1.0
    bin_list = [
        {
            "low": round(float(edges[i]), 2),
            "high": round(float(edges[i + 1]), 2),
            "mid": round(float((edges[i] + edges[i + 1]) / 2.0), 2),
            "vol": int(vols[i]),
            "norm": round(float(vols[i] / max_bin), 3),
            "is_poc": i == poc_idx,
        }
        for i in range(bins)
    ]
    return {
        "poc": poc_price,
        "val": round(float(edges[l_idx]), 2),
        "vah": round(float(edges[r_idx + 1]), 2),
        "bins": bin_list,
    }


def analyze_timeframe(df: pd.DataFrame, timeframe: str = "5m") -> Dict[str, Any]:
    if df is None or df.empty or len(df) < 25:
        return {}

    close = df["Close"].astype(float)
    vwap = _session_vwap(df)
    ema9 = _ema(close, 9)
    ema21 = _ema(close, 21)
    ema50 = _ema(close, 50)
    sma50 = close.rolling(50, min_periods=50).mean()
    rsi = _rsi(close, 14)
    atr = _atr(df, 14)

    ema12 = _ema(close, 12)
    ema26 = _ema(close, 26)
    macd_line = ema12 - ema26
    macd_sig = _ema(macd_line, 9)
    macd_hist = macd_line - macd_sig

    st_val, st_dir = _supertrend(df, 10, 3.0)

    bb_mid = close.rolling(20).mean().bfill()
    bb_std = close.rolling(20).std().fillna(0.0)
    bb_upper = bb_mid + 2.0 * bb_std
    bb_lower = bb_mid - 2.0 * bb_std

    vol = df["Volume"].astype(float)
    avg_vol20 = vol.rolling(20, min_periods=1).mean().replace(0.0, 1.0)
    rel_vol = float(vol.iloc[-1] / avg_vol20.iloc[-1])

    # Session splits (Current Day vs Previous Day)
    dates = sorted(set(df.index.date))
    curr_date = dates[-1]
    curr_df = df[df.index.date == curr_date]
    prev_df = df[df.index.date == dates[-2]] if len(dates) >= 2 else curr_df

    pdh = round(float(prev_df["High"].max()), 2)
    pdl = round(float(prev_df["Low"].min()), 2)
    pdc = round(float(prev_df["Close"].iloc[-1]), 2)

    # Classic Pivots + CPR
    pivot = round((pdh + pdl + pdc) / 3.0, 2)
    bc = round((pdh + pdl) / 2.0, 2)
    tc = round((pivot - bc) + pivot, 2)
    cpr_low, cpr_high = min(bc, tc), max(bc, tc)
    r1 = round(2 * pivot - pdl, 2)
    s1 = round(2 * pivot - pdh, 2)
    r2 = round(pivot + (pdh - pdl), 2)
    s2 = round(pivot - (pdh - pdl), 2)

    # Opening Range: first 15 minutes of current session (first 3 bars on 5m, 1 bar on 15m)
    bar_mins = 5
    if len(curr_df) >= 2:
        diff_m = int((curr_df.index[1] - curr_df.index[0]).total_seconds() // 60)
        if diff_m >= 10:
            bar_mins = 15
    orb_bars = 3 if bar_mins <= 5 else 1
    orb_slice = curr_df.iloc[: min(len(curr_df), orb_bars)]
    orb_high = round(float(orb_slice["High"].max()), 2) if not orb_slice.empty else pdh
    orb_low = round(float(orb_slice["Low"].min()), 2) if not orb_slice.empty else pdl

    vp = compute_volume_profile(df.tail(90), bins=16)
    ma_phase = evaluate_stock_ma_phase_signal("", df, timeframe=timeframe)
    fib = ma_phase["fibonacci"]
    ma20_200 = ma_phase["ma20_200"]
    market_phase = ma_phase["market_phase"]

    ltp = float(close.iloc[-1])
    return {
        "ltp": round(ltp, 2),
        "vwap": round(float(vwap.iloc[-1]), 2),
        "ema9": round(float(ema9.iloc[-1]), 2),
        "ema21": round(float(ema21.iloc[-1]), 2),
        "ema50": round(float(ema50.iloc[-1]), 2),
        "sma50": round(float(sma50.dropna().iloc[-1]), 2) if not sma50.dropna().empty else 0.0,
        "ma20": ma20_200.get("ma20", 0.0),
        "ma200": ma20_200.get("ma200", 0.0),
        "rsi": round(float(rsi.iloc[-1]), 2),
        "macd": round(float(macd_line.iloc[-1]), 3),
        "macd_signal": round(float(macd_sig.iloc[-1]), 3),
        "macd_hist": round(float(macd_hist.iloc[-1]), 3),
        "supertrend": round(float(st_val.iloc[-1]), 2),
        "supertrend_dir": int(st_dir.iloc[-1]),
        "atr": round(float(atr.iloc[-1]), 2),
        "bb_upper": round(float(bb_upper.iloc[-1]), 2),
        "bb_mid": round(float(bb_mid.iloc[-1]), 2),
        "bb_lower": round(float(bb_lower.iloc[-1]), 2),
        "rel_volume": round(rel_vol, 2),
        "volume_profile": vp,
        "fibonacci": fib,
        "ma20_200": {k: v for k, v in ma20_200.items() if not k.startswith("series_")},
        "market_phase": market_phase,
        "orb_high": orb_high,
        "orb_low": orb_low,
        "pdh": pdh,
        "pdl": pdl,
        "pdc": pdc,
        "pivots": {"p": pivot, "r1": r1, "r2": r2, "s1": s1, "s2": s2},
        "cpr": {"pivot": pivot, "tc": cpr_high, "bc": cpr_low, "narrow": ((cpr_high - cpr_low) / max(1.0, ltp)) < 0.0025},
        "series": {
            "vwap": [round(float(x), 2) for x in vwap.values],
            "ema9": [round(float(x), 2) for x in ema9.values],
            "ema21": [round(float(x), 2) for x in ema21.values],
            "ema50": [round(float(x), 2) for x in ema50.values],
            "sma50": [round(float(x), 2) if pd.notna(x) else None for x in sma50.values],
            "ma20": ma20_200.get("series_ma20", []),
            "ma200": ma20_200.get("series_ma200", []),
            "rsi": [round(float(x), 1) for x in rsi.values],
            "macd": [round(float(x), 3) for x in macd_line.values],
            "macd_signal": [round(float(x), 3) for x in macd_sig.values],
            "macd_hist": [round(float(x), 3) for x in macd_hist.values],
            "bb_upper": [round(float(x), 2) for x in bb_upper.values],
            "bb_lower": [round(float(x), 2) for x in bb_lower.values],
            "supertrend": [round(float(x), 2) for x in st_val.values],
            "supertrend_dir": [int(x) for x in st_dir.values],
        },
    }


class TechnicalAgent(BaseAgent):
    agent_name = "technical_agent"

    def __init__(self, market_adapter: MarketDataAdapter, storage: Optional[AssistantStorage] = None):
        super().__init__(storage=storage)
        self.market = market_adapter

    def analyze_from_dfs(self, symbol: str, df_5m: pd.DataFrame, df_15m: pd.DataFrame) -> AgentResult:
        t5 = analyze_timeframe(df_5m, timeframe="5m")
        t15 = analyze_timeframe(df_15m, timeframe="15m") if df_15m is not None and not df_15m.empty else t5

        if not t5:
            return self.build_result(
                symbol=symbol,
                confidence=0,
                bias="NEUTRAL",
                summary=f"Insufficient 5m data for {symbol}.",
                reasons=["Fewer than 25 intraday bars returned."],
            )

        ltp = t5["ltp"]
        reasons: List[str] = []

        # Score Trend (VWAP + EMA 9/21/50 + Supertrend on 5m & 15m)
        trend_score = 0
        if ltp > t5["vwap"]:
            trend_score += 20
            reasons.append(f"5m LTP ₹{ltp:.2f} > VWAP ₹{t5['vwap']:.2f}")
        else:
            trend_score -= 20
            reasons.append(f"5m LTP ₹{ltp:.2f} < VWAP ₹{t5['vwap']:.2f}")

        if t5["ema9"] > t5["ema21"] > t5["ema50"]:
            trend_score += 20
            reasons.append("5m EMA bullish stack (9 > 21 > 50)")
        elif t5["ema9"] < t5["ema21"] < t5["ema50"]:
            trend_score -= 20
            reasons.append("5m EMA bearish stack (9 < 21 < 50)")

        if t5["supertrend_dir"] == 1 and t15.get("supertrend_dir") == 1:
            trend_score += 18
            reasons.append("Dual-TF Supertrend bullish (5m & 15m)")
        elif t5["supertrend_dir"] == -1 and t15.get("supertrend_dir") == -1:
            trend_score -= 18
            reasons.append("Dual-TF Supertrend bearish (5m & 15m)")

        # Momentum (RSI + MACD)
        mom_score = 0
        if t5["rsi"] >= 55 and t5["rsi"] <= 76:
            mom_score += 15
            reasons.append(f"RSI(14) bullish momentum {t5['rsi']}")
        elif t5["rsi"] <= 45 and t5["rsi"] >= 24:
            mom_score -= 15
            reasons.append(f"RSI(14) bearish momentum {t5['rsi']}")

        if t5["macd_hist"] > 0 and t5["macd"] > t5["macd_signal"]:
            mom_score += 12
            reasons.append("MACD above signal (+hist)")
        elif t5["macd_hist"] < 0 and t5["macd"] < t5["macd_signal"]:
            mom_score -= 12
            reasons.append("MACD below signal (-hist)")

        # Key Structural Pivots & Volume
        if t5["rel_volume"] >= 1.25:
            reasons.append(f"Relative volume surge {t5['rel_volume']}x (POC ₹{t5['volume_profile']['poc']})")

        if ltp > t5["cpr"]["tc"]:
            trend_score += 8
            reasons.append(f"Price above CPR TC ₹{t5['cpr']['tc']}")
        elif ltp < t5["cpr"]["bc"]:
            trend_score -= 8
            reasons.append(f"Price below CPR BC ₹{t5['cpr']['bc']}")

        fib = t5.get("fibonacci") or {}
        if fib.get("levels"):
            gp = fib["golden_pocket"]
            reasons.append(
                f"Fib {fib['direction']} Nearest {fib['nearest_level']} ₹{fib['nearest_price']} (Golden Pocket ₹{gp[0]}–₹{gp[1]})"
            )
        ma200 = t5.get("ma20_200") or {}
        if ma200.get("available"):
            reasons.append(
                f"MA20/200 {ma200['ma20']}/{ma200['ma200']} [{ma200['ma20_posture']}/{ma200['ma200_posture']}] Valid={ma200['posture_valid']} Cross={ma200['cross_status']}"
            )
        ph = t5.get("market_phase") or {}
        if ph.get("expected_change"):
            reasons.append(f"Phase: {ph['expected_change']} ({ph.get('expected_time_ist', 'Monitoring')})")

        total = trend_score + mom_score
        if total >= 22:
            bias = "BULLISH"
        elif total <= -22:
            bias = "BEARISH"
        else:
            bias = "NEUTRAL"

        conf = min(96, max(25, int(45 + abs(total) * 0.55)))

        trend_bias = "BULLISH" if trend_score >= 15 else ("BEARISH" if trend_score <= -15 else "NEUTRAL")
        mom_bias = "BULLISH" if mom_score >= 10 else ("BEARISH" if mom_score <= -10 else "NEUTRAL")
        vol_bias = "NEUTRAL"  # volume confirms, it does not vote direction (was double-counting trend/momentum)

        return self.build_result(
            symbol=symbol,
            confidence=conf,
            bias=bias,
            summary=f"{symbol} Tech={bias} (conf={conf}) | VWAP=₹{t5['vwap']}, RSI={t5['rsi']}, RelVol={t5['rel_volume']}x",
            reasons=reasons,
            data={
                "tf_5m": t5,
                "tf_15m": t15,
                "factor_votes": {
                    "trend": trend_bias,
                    "momentum": mom_bias,
                    "volume": vol_bias,
                },
            },
        )

    def analyze(self, symbol: str) -> AgentResult:
        df_5m = self.market.get_ohlcv(symbol, interval="5m", period="5d")
        df_15m = self.market.get_ohlcv(symbol, interval="15m", period="15d")
        return self.analyze_from_dfs(symbol, df_5m, df_15m)
