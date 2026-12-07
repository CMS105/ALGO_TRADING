"""
agents/smc_agent.py — Agent 5: Smart Money Concepts (SMC) Structural Analysis.
Detects: Market Structure (HH/HL/LH/LL), BOS, CHoCH, Order Blocks, Fair Value Gaps (FVG),
Liquidity Sweeps (Equal Highs/Lows & PDH/PDL), Premium/Discount Equilibrium Zones, and Breaker Blocks.
Outputs chart-ready overlay zones for the frontend candlestick chart.
"""

from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd

from adapters.base import MarketDataAdapter
from agents.base import BaseAgent
from core.models import AgentResult, SMCZone
from core.storage import AssistantStorage


class SMCAgent(BaseAgent):
    agent_name = "smc_agent"

    def __init__(self, market_adapter: MarketDataAdapter, storage: Optional[AssistantStorage] = None):
        super().__init__(storage=storage)
        self.market = market_adapter

    def analyze_df(self, symbol: str, df: pd.DataFrame, pdh: float = 0.0, pdl: float = 0.0) -> AgentResult:
        if df is None or df.empty or len(df) < 25:
            return self.build_result(
                symbol=symbol,
                confidence=0,
                bias="NEUTRAL",
                summary=f"Insufficient bars for SMC analysis on {symbol}.",
                data={"zones": [], "swings": []},
            )

        sub = df.tail(100)
        offset = len(df) - len(sub)
        o = sub["Open"].values.astype(float)
        h = sub["High"].values.astype(float)
        l = sub["Low"].values.astype(float)
        c = sub["Close"].values.astype(float)
        n = len(sub)
        ltp = c[-1]

        zones: List[SMCZone] = []
        swings: List[Dict[str, Any]] = []
        reasons: List[str] = []

        # 1. Detect Swing Highs & Swing Lows (HH / HL / LH / LL)
        sh_pts: List[tuple[int, float]] = []
        sl_pts: List[tuple[int, float]] = []
        rad = 3
        for i in range(rad, n - rad):
            if h[i] == np.max(h[i - rad : i + rad + 1]):
                label = "HH" if (not sh_pts or h[i] > sh_pts[-1][1]) else "LH"
                sh_pts.append((i, float(h[i])))
                swings.append({"idx": offset + i, "price": round(float(h[i]), 2), "label": label})
            if l[i] == np.min(l[i - rad : i + rad + 1]):
                label = "HL" if (not sl_pts or l[i] > sl_pts[-1][1]) else "LL"
                sl_pts.append((i, float(l[i])))
                swings.append({"idx": offset + i, "price": round(float(l[i]), 2), "label": label})

        # Determine prevailing swing structure trend
        struct_trend = "NEUTRAL"
        if len(sh_pts) >= 2 and len(sl_pts) >= 2:
            hh = sh_pts[-1][1] > sh_pts[-2][1]
            hl = sl_pts[-1][1] > sl_pts[-2][1]
            lh = sh_pts[-1][1] < sh_pts[-2][1]
            ll = sl_pts[-1][1] < sl_pts[-2][1]
            if hh and hl:
                struct_trend = "BULLISH"
                reasons.append("Market structure: HH + HL uptrend.")
            elif lh and ll:
                struct_trend = "BEARISH"
                reasons.append("Market structure: LH + LL downtrend.")

        # 2. BOS & CHoCH Detection
        bos_dir = "NEUTRAL"
        choch_dir = "NEUTRAL"
        if sh_pts:
            last_sh_i, last_sh_p = sh_pts[-1]
            if c[-1] > last_sh_p or np.max(c[last_sh_i + 1 :]) > last_sh_p:
                if struct_trend == "BEARISH":
                    choch_dir = "BULLISH"
                    zones.append(SMCZone("CHOCH", "BULLISH", last_sh_p, last_sh_p, offset + last_sh_i, offset + n - 1, f"CHoCH ▲ {last_sh_p:.2f}"))
                    reasons.append(f"Bullish CHoCH reversing structure above ₹{last_sh_p:.2f}")
                else:
                    bos_dir = "BULLISH"
                    zones.append(SMCZone("BOS", "BULLISH", last_sh_p, last_sh_p, offset + last_sh_i, offset + n - 1, f"BOS ▲ {last_sh_p:.2f}"))
                    reasons.append(f"Bullish BOS confirming upside above ₹{last_sh_p:.2f}")

        if sl_pts:
            last_sl_i, last_sl_p = sl_pts[-1]
            if c[-1] < last_sl_p or np.min(c[last_sl_i + 1 :]) < last_sl_p:
                if struct_trend == "BULLISH":
                    choch_dir = "BEARISH"
                    zones.append(SMCZone("CHOCH", "BEARISH", last_sl_p, last_sl_p, offset + last_sl_i, offset + n - 1, f"CHoCH ▼ {last_sl_p:.2f}"))
                    reasons.append(f"Bearish CHoCH reversing structure below ₹{last_sl_p:.2f}")
                else:
                    bos_dir = "BEARISH"
                    zones.append(SMCZone("BOS", "BEARISH", last_sl_p, last_sl_p, offset + last_sl_i, offset + n - 1, f"BOS ▼ {last_sl_p:.2f}"))
                    reasons.append(f"Bearish BOS confirming downside below ₹{last_sl_p:.2f}")

        # 3. Order Blocks (OB) & Breaker Blocks
        avg_body = float(np.mean(np.abs(c - o))) or 0.5
        for i in range(max(2, n - 40), n - 2):
            # Bullish OB: Bearish candle i followed by strong upward displacement over bars i+1..i+2
            if c[i] < o[i] and (c[i + 1] - o[i + 1]) > 1.3 * avg_body and c[i + 2] > h[i]:
                ob_lo, ob_hi = round(float(l[i]), 2), round(float(h[i]), 2)
                broken_down = np.min(c[i + 2 :]) < ob_lo
                if broken_down:
                    zones.append(SMCZone("BREAKER", "BEARISH", ob_lo, ob_hi, offset + i, offset + n - 1, "Bear Breaker", mitigated=True))
                else:
                    zones.append(SMCZone("OB", "BULLISH", ob_lo, ob_hi, offset + i, offset + n - 1, "Bull OB"))
            # Bearish OB: Bullish candle i followed by sharp drop
            elif c[i] > o[i] and (o[i + 1] - c[i + 1]) > 1.3 * avg_body and c[i + 2] < l[i]:
                ob_lo, ob_hi = round(float(l[i]), 2), round(float(h[i]), 2)
                broken_up = np.max(c[i + 2 :]) > ob_hi
                if broken_up:
                    zones.append(SMCZone("BREAKER", "BULLISH", ob_lo, ob_hi, offset + i, offset + n - 1, "Bull Breaker", mitigated=True))
                else:
                    zones.append(SMCZone("OB", "BEARISH", ob_lo, ob_hi, offset + i, offset + n - 1, "Bear OB"))

        # Keep latest 4 OBs/Breakers so chart stays clean
        obs = [z for z in zones if z.kind in ("OB", "BREAKER")][-4:]
        non_obs = [z for z in zones if z.kind not in ("OB", "BREAKER")]
        zones = non_obs + obs

        # 4. Fair Value Gaps (FVG)
        fvgs: List[SMCZone] = []
        for i in range(max(2, n - 35), n):
            if l[i] > h[i - 2]:
                f_lo, f_hi = round(float(h[i - 2]), 2), round(float(l[i]), 2)
                mit = bool(i < n - 1 and np.min(l[i + 1 :]) <= f_lo)
                if not mit:
                    fvgs.append(SMCZone("FVG", "BULLISH", f_lo, f_hi, offset + i - 2, offset + n - 1, "Bull FVG"))
            elif h[i] < l[i - 2]:
                f_lo, f_hi = round(float(h[i]), 2), round(float(l[i - 2]), 2)
                mit = bool(i < n - 1 and np.max(h[i + 1 :]) >= f_hi)
                if not mit:
                    fvgs.append(SMCZone("FVG", "BEARISH", f_lo, f_hi, offset + i - 2, offset + n - 1, "Bear FVG"))
        zones.extend(fvgs[-4:])

        # 5. Liquidity Sweeps (Equal Highs/Lows + PDH/PDL sweeps)
        if len(sh_pts) >= 2 and abs(sh_pts[-1][1] - sh_pts[-2][1]) / max(1e-6, sh_pts[-1][1]) <= 0.0025:
            eq_h = sh_pts[-1][1]
            if np.max(h[-5:]) > eq_h and c[-1] < eq_h:
                zones.append(SMCZone("LIQUIDITY_SWEEP", "BEARISH", eq_h, float(np.max(h[-5:])), offset + n - 5, offset + n - 1, f"EQH Sweep ▼ {eq_h:.2f}"))
                reasons.append(f"Liquidity sweep above Equal Highs ₹{eq_h:.2f}")

        if len(sl_pts) >= 2 and abs(sl_pts[-1][1] - sl_pts[-2][1]) / max(1e-6, sl_pts[-1][1]) <= 0.0025:
            eq_l = sl_pts[-1][1]
            if np.min(l[-5:]) < eq_l and c[-1] > eq_l:
                zones.append(SMCZone("LIQUIDITY_SWEEP", "BULLISH", float(np.min(l[-5:])), eq_l, offset + n - 5, offset + n - 1, f"EQL Sweep ▲ {eq_l:.2f}"))
                reasons.append(f"Liquidity sweep below Equal Lows ₹{eq_l:.2f}")

        if pdh > 0 and np.max(h[-6:]) > pdh and c[-1] < pdh:
            zones.append(SMCZone("LIQUIDITY_SWEEP", "BEARISH", pdh, float(np.max(h[-6:])), offset + n - 6, offset + n - 1, f"PDH Sweep ▼ {pdh:.2f}"))
            reasons.append(f"PDH liquidity sweep ₹{pdh:.2f}")
        if pdl > 0 and np.min(l[-6:]) < pdl and c[-1] > pdl:
            zones.append(SMCZone("LIQUIDITY_SWEEP", "BULLISH", float(np.min(l[-6:])), pdl, offset + n - 6, offset + n - 1, f"PDL Sweep ▲ {pdl:.2f}"))
            reasons.append(f"PDL liquidity sweep ₹{pdl:.2f}")

        # 6. Premium / Discount Equilibrium Zone
        rng_hi = round(float(np.max(h[-30:])), 2)
        rng_lo = round(float(np.min(l[-30:])), 2)
        eq = round((rng_hi + rng_lo) / 2.0, 2)
        zone_pos = "DISCOUNT" if ltp <= eq else "PREMIUM"
        zones.append(SMCZone("DISCOUNT", "BULLISH", rng_lo, eq, max(0, offset + n - 30), offset + n - 1, f"Discount < ₹{eq:.2f}"))
        zones.append(SMCZone("PREMIUM", "BEARISH", eq, rng_hi, max(0, offset + n - 30), offset + n - 1, f"Premium > ₹{eq:.2f}"))
        reasons.append(f"Price in {zone_pos} zone (EQ=₹{eq:.2f})")

        # Compute SMC directional bias & confidence
        bull_score, bear_score = 0, 0
        if struct_trend == "BULLISH":
            bull_score += 22
        elif struct_trend == "BEARISH":
            bear_score += 22
        if bos_dir == "BULLISH" or choch_dir == "BULLISH":
            bull_score += 24
        if bos_dir == "BEARISH" or choch_dir == "BEARISH":
            bear_score += 24
        if zone_pos == "DISCOUNT":
            bull_score += 10
        else:
            bear_score += 10
        for z in zones:
            if z.kind in ("OB", "FVG", "LIQUIDITY_SWEEP", "BREAKER"):
                if z.direction == "BULLISH":
                    bull_score += 8
                elif z.direction == "BEARISH":
                    bear_score += 8

        bias = "BULLISH" if bull_score > bear_score + 8 else ("BEARISH" if bear_score > bull_score + 8 else "NEUTRAL")
        conf = min(95, max(35, int(45 + abs(bull_score - bear_score) * 0.8)))

        return self.build_result(
            symbol=symbol,
            confidence=conf,
            bias=bias,
            summary=f"{symbol} SMC={bias} ({zone_pos}, {len(zones)} zones marked)",
            reasons=reasons[:6],
            data={
                "zones": [z.to_dict() for z in zones],
                "swings": swings[-12:],
                "equilibrium": eq,
                "zone_position": zone_pos,
            },
        )

    def analyze(self, symbol: str, pdh: float = 0.0, pdl: float = 0.0) -> AgentResult:
        df_5m = self.market.get_ohlcv(symbol, interval="5m", period="5d")
        return self.analyze_df(symbol, df_5m, pdh=pdh, pdl=pdl)
