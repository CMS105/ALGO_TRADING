"""
agents/pattern_agent.py — Agent 4: Intraday & Classical Chart Pattern Detector.
Detects: ORB breakout/breakdown, flag/pennant, double top/bottom, head & shoulders,
cup & handle, ascending/descending triangle, engulfing, hammer/shooting star,
inside bar, and gap-up/gap-down fill or continuation.
"""

from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd

from adapters.base import MarketDataAdapter
from agents.base import BaseAgent
from core.models import AgentResult, PatternDetection
from core.storage import AssistantStorage


def _local_extrema(arr: np.ndarray, radius: int = 3) -> tuple[List[int], List[int]]:
    highs, lows = [], []
    n = len(arr)
    for i in range(radius, n - radius):
        window = arr[i - radius : i + radius + 1]
        if arr[i] == np.max(window):
            highs.append(i)
        if arr[i] == np.min(window):
            lows.append(i)
    return highs, lows


class PatternAgent(BaseAgent):
    agent_name = "pattern_agent"

    def __init__(self, market_adapter: MarketDataAdapter, storage: Optional[AssistantStorage] = None):
        super().__init__(storage=storage)
        self.market = market_adapter

    def detect_patterns(self, df: pd.DataFrame, orb_high: float = 0.0, orb_low: float = 0.0) -> List[PatternDetection]:
        patterns: List[PatternDetection] = []
        if df is None or df.empty or len(df) < 20:
            return patterns

        # Evaluate recent 80 bars cleanly
        sub = df.tail(80)
        offset = len(df) - len(sub)
        o = sub["Open"].values.astype(float)
        h = sub["High"].values.astype(float)
        l = sub["Low"].values.astype(float)
        c = sub["Close"].values.astype(float)
        n = len(sub)
        ltp = c[-1]
        rng_avg = float(np.mean(h[-14:] - l[-14:])) or max(0.5, ltp * 0.005)

        # 1. ORB Breakout / Breakdown
        if orb_high > 0 and orb_low > 0:
            if c[-1] > orb_high and c[-2] <= orb_high * 1.002:
                patterns.append(PatternDetection(
                    name="ORB_BREAKOUT",
                    direction="BULLISH",
                    confidence=78,
                    trigger_price=round(orb_high, 2),
                    target_price=round(orb_high + 2.0 * (orb_high - orb_low), 2),
                    stop_price=round(max(orb_low, orb_high - 1.2 * rng_avg), 2),
                    start_idx=max(0, offset + n - 12),
                    end_idx=offset + n - 1,
                    note=f"15m ORB breakout above ₹{orb_high:.2f}",
                ))
            elif c[-1] < orb_low and c[-2] >= orb_low * 0.998:
                patterns.append(PatternDetection(
                    name="ORB_BREAKDOWN",
                    direction="BEARISH",
                    confidence=78,
                    trigger_price=round(orb_low, 2),
                    target_price=round(max(0.5, orb_low - 2.0 * (orb_high - orb_low)), 2),
                    stop_price=round(min(orb_high, orb_low + 1.2 * rng_avg), 2),
                    start_idx=max(0, offset + n - 12),
                    end_idx=offset + n - 1,
                    note=f"15m ORB breakdown below ₹{orb_low:.2f}",
                ))

        # 2. Bull / Bear Flag & Pennant (sharp pole followed by narrow consolidation)
        if n >= 18:
            pole_chg = (c[-7] - c[-15]) / max(1e-6, c[-15])
            cons_range = (np.max(h[-6:]) - np.min(l[-6:])) / max(1e-6, c[-1])
            pole_range = abs(c[-7] - c[-15]) / max(1e-6, c[-15])
            if pole_chg > 0.012 and cons_range < pole_range * 0.55 and c[-1] >= c[-7] * 0.993:
                patterns.append(PatternDetection(
                    name="BULL_FLAG",
                    direction="BULLISH",
                    confidence=74,
                    trigger_price=round(float(np.max(h[-6:])), 2),
                    target_price=round(float(ltp + (c[-7] - c[-15]) * 0.8), 2),
                    stop_price=round(float(np.min(l[-6:])), 2),
                    start_idx=offset + n - 15,
                    end_idx=offset + n - 1,
                    note="Impulse pole followed by tight flag consolidation.",
                ))
            elif pole_chg < -0.012 and cons_range < pole_range * 0.55 and c[-1] <= c[-7] * 1.007:
                patterns.append(PatternDetection(
                    name="BEAR_FLAG",
                    direction="BEARISH",
                    confidence=74,
                    trigger_price=round(float(np.min(l[-6:])), 2),
                    target_price=round(float(max(0.5, ltp - abs(c[-7] - c[-15]) * 0.8)), 2),
                    stop_price=round(float(np.max(h[-6:])), 2),
                    start_idx=offset + n - 15,
                    end_idx=offset + n - 1,
                    note="Downside pole followed by tight bear flag.",
                ))

        # Swing extrema for structural multi-bar patterns
        sw_h, sw_l = _local_extrema(h, radius=3)
        _, sw_l_only = _local_extrema(l, radius=3)
        sw_l = sw_l_only if len(sw_l_only) >= 2 else sw_l

        # 3. Double Top / Double Bottom
        if len(sw_h) >= 2:
            i1, i2 = sw_h[-2], sw_h[-1]
            if i2 - i1 >= 5 and abs(h[i1] - h[i2]) / max(1e-6, h[i1]) <= 0.006:
                neck = float(np.min(l[i1 : i2 + 1]))
                if ltp <= neck * 1.004:
                    patterns.append(PatternDetection(
                        name="DOUBLE_TOP",
                        direction="BEARISH",
                        confidence=76,
                        trigger_price=round(neck, 2),
                        target_price=round(max(0.5, neck - (h[i2] - neck)), 2),
                        stop_price=round(float(max(h[i1], h[i2])), 2),
                        start_idx=offset + i1,
                        end_idx=offset + n - 1,
                        note=f"Double top peaks ~₹{h[i2]:.2f}, neckline ₹{neck:.2f}",
                    ))

        if len(sw_l) >= 2:
            i1, i2 = sw_l[-2], sw_l[-1]
            if i2 - i1 >= 5 and abs(l[i1] - l[i2]) / max(1e-6, l[i1]) <= 0.006:
                neck = float(np.max(h[i1 : i2 + 1]))
                if ltp >= neck * 0.996:
                    patterns.append(PatternDetection(
                        name="DOUBLE_BOTTOM",
                        direction="BULLISH",
                        confidence=76,
                        trigger_price=round(neck, 2),
                        target_price=round(neck + (neck - l[i2]), 2),
                        stop_price=round(float(min(l[i1], l[i2])), 2),
                        start_idx=offset + i1,
                        end_idx=offset + n - 1,
                        note=f"Double bottom lows ~₹{l[i2]:.2f}, neckline ₹{neck:.2f}",
                    ))

        # 4. Head & Shoulders / Inverse H&S
        if len(sw_h) >= 3:
            ls, hd, rs = sw_h[-3], sw_h[-2], sw_h[-1]
            if h[hd] > h[ls] * 1.003 and h[hd] > h[rs] * 1.003 and abs(h[ls] - h[rs]) / max(1e-6, h[hd]) <= 0.012:
                neck = float(min(np.min(l[ls:hd]), np.min(l[hd:rs])))
                if ltp <= neck * 1.005:
                    patterns.append(PatternDetection(
                        name="HEAD_AND_SHOULDERS",
                        direction="BEARISH",
                        confidence=80,
                        trigger_price=round(neck, 2),
                        target_price=round(max(0.5, neck - (h[hd] - neck)), 2),
                        stop_price=round(float(h[rs]), 2),
                        start_idx=offset + ls,
                        end_idx=offset + rs,
                        note=f"H&S top at ₹{h[hd]:.2f} testing neckline ₹{neck:.2f}",
                    ))
        if len(sw_l) >= 3:
            ls, hd, rs = sw_l[-3], sw_l[-2], sw_l[-1]
            if l[hd] < l[ls] * 0.997 and l[hd] < l[rs] * 0.997 and abs(l[ls] - l[rs]) / max(1e-6, l[hd]) <= 0.012:
                neck = float(max(np.max(h[ls:hd]), np.max(h[hd:rs])))
                if ltp >= neck * 0.995:
                    patterns.append(PatternDetection(
                        name="INVERSE_H_AND_S",
                        direction="BULLISH",
                        confidence=80,
                        trigger_price=round(neck, 2),
                        target_price=round(neck + (neck - l[hd]), 2),
                        stop_price=round(float(l[rs]), 2),
                        start_idx=offset + ls,
                        end_idx=offset + rs,
                        note=f"Inverse H&S bottom ₹{l[hd]:.2f} approaching neckline ₹{neck:.2f}",
                    ))

        # 5. Cup & Handle
        if n >= 35:
            rim_l = float(np.max(h[-35:-24]))
            cup_low = float(np.min(l[-24:-9]))
            rim_r = float(np.max(h[-9:-4]))
            handle_low = float(np.min(l[-4:]))
            depth = rim_l - cup_low
            if depth > 1.5 * rng_avg and abs(rim_l - rim_r) / max(1e-6, rim_l) < 0.008 and handle_low > cup_low + 0.55 * depth:
                patterns.append(PatternDetection(
                    name="CUP_AND_HANDLE",
                    direction="BULLISH",
                    confidence=75,
                    trigger_price=round(rim_r, 2),
                    target_price=round(rim_r + depth * 0.85, 2),
                    stop_price=round(handle_low, 2),
                    start_idx=offset + n - 35,
                    end_idx=offset + n - 1,
                    note=f"Cup & handle base ₹{cup_low:.2f}, rim breakout ₹{rim_r:.2f}",
                ))

        # 6. Ascending / Descending Triangle
        if len(sw_h) >= 2 and len(sw_l) >= 2:
            h1, h2 = h[sw_h[-2]], h[sw_h[-1]]
            l1, l2 = l[sw_l[-2]], l[sw_l[-1]]
            if abs(h1 - h2) / max(1e-6, h1) < 0.005 and l2 > l1 * 1.003:
                patterns.append(PatternDetection(
                    name="ASCENDING_TRIANGLE",
                    direction="BULLISH",
                    confidence=73,
                    trigger_price=round(float(max(h1, h2)), 2),
                    target_price=round(float(max(h1, h2) + (h1 - l1)), 2),
                    stop_price=round(float(l2), 2),
                    start_idx=offset + min(sw_h[-2], sw_l[-2]),
                    end_idx=offset + n - 1,
                    note=f"Flat resistance ₹{max(h1,h2):.2f} with higher lows.",
                ))
            elif abs(l1 - l2) / max(1e-6, l1) < 0.005 and h2 < h1 * 0.997:
                patterns.append(PatternDetection(
                    name="DESCENDING_TRIANGLE",
                    direction="BEARISH",
                    confidence=73,
                    trigger_price=round(float(min(l1, l2)), 2),
                    target_price=round(float(max(0.5, min(l1, l2) - (h1 - l1))), 2),
                    stop_price=round(float(h2), 2),
                    start_idx=offset + min(sw_h[-2], sw_l[-2]),
                    end_idx=offset + n - 1,
                    note=f"Flat support ₹{min(l1,l2):.2f} with lower highs.",
                ))

        # 7. Bullish / Bearish Engulfing (latest bar vs prior bar)
        if n >= 2:
            prev_body = abs(c[-2] - o[-2])
            curr_body = abs(c[-1] - o[-1])
            if c[-2] < o[-2] and c[-1] > o[-1] and o[-1] <= c[-2] and c[-1] >= o[-2] and curr_body > prev_body * 1.05:
                patterns.append(PatternDetection(
                    name="BULLISH_ENGULFING",
                    direction="BULLISH",
                    confidence=71,
                    trigger_price=round(h[-1], 2),
                    target_price=round(ltp + 2.0 * (h[-1] - min(l[-1], l[-2])), 2),
                    stop_price=round(float(min(l[-1], l[-2])), 2),
                    start_idx=offset + n - 2,
                    end_idx=offset + n - 1,
                    note="Bullish engulfing bar rejecting lows.",
                ))
            elif c[-2] > o[-2] and c[-1] < o[-1] and o[-1] >= c[-2] and c[-1] <= o[-2] and curr_body > prev_body * 1.05:
                patterns.append(PatternDetection(
                    name="BEARISH_ENGULFING",
                    direction="BEARISH",
                    confidence=71,
                    trigger_price=round(l[-1], 2),
                    target_price=round(max(0.5, ltp - 2.0 * (max(h[-1], h[-2]) - l[-1])), 2),
                    stop_price=round(float(max(h[-1], h[-2])), 2),
                    start_idx=offset + n - 2,
                    end_idx=offset + n - 1,
                    note="Bearish engulfing bar rejecting highs.",
                ))

        # 8. Hammer / Shooting Star
        body = abs(c[-1] - o[-1])
        upper_wick = h[-1] - max(o[-1], c[-1])
        lower_wick = min(o[-1], c[-1]) - l[-1]
        if lower_wick >= max(0.05, 2.0 * max(body, 0.01)) and upper_wick <= body * 0.6 and l[-1] <= np.min(l[-6:]):
            patterns.append(PatternDetection(
                name="HAMMER",
                direction="BULLISH",
                confidence=69,
                trigger_price=round(h[-1], 2),
                target_price=round(h[-1] + 2.0 * (h[-1] - l[-1]), 2),
                stop_price=round(l[-1], 2),
                start_idx=offset + n - 1,
                end_idx=offset + n - 1,
                note="Bullish hammer rejection wick at local low.",
            ))
        elif upper_wick >= max(0.05, 2.0 * max(body, 0.01)) and lower_wick <= body * 0.6 and h[-1] >= np.max(h[-6:]):
            patterns.append(PatternDetection(
                name="SHOOTING_STAR",
                direction="BEARISH",
                confidence=69,
                trigger_price=round(l[-1], 2),
                target_price=round(max(0.5, l[-1] - 2.0 * (h[-1] - l[-1])), 2),
                stop_price=round(h[-1], 2),
                start_idx=offset + n - 1,
                end_idx=offset + n - 1,
                note="Bearish shooting star wick at local high.",
            ))

        # 9. Inside Bar
        if n >= 3 and h[-1] < h[-2] and l[-1] > l[-2]:
            ib_dir = "BULLISH" if c[-1] >= o[-1] else "BEARISH"
            patterns.append(PatternDetection(
                name="INSIDE_BAR",
                direction=ib_dir,
                confidence=66,
                trigger_price=round(h[-2] if ib_dir == "BULLISH" else l[-2], 2),
                target_price=round(h[-2] + 1.8 * (h[-2] - l[-2]) if ib_dir == "BULLISH" else max(0.5, l[-2] - 1.8 * (h[-2] - l[-2])), 2),
                stop_price=round(l[-2] if ib_dir == "BULLISH" else h[-2], 2),
                start_idx=offset + n - 2,
                end_idx=offset + n - 1,
                note="Inside bar compression coiled for expansion.",
            ))

        # 10. Gap-Up / Gap-Down Fill vs Continuation
        dates = sorted(set(df.index.date))
        if len(dates) >= 2:
            prev_df = df[df.index.date == dates[-2]]
            curr_df = df[df.index.date == dates[-1]]
            if not prev_df.empty and not curr_df.empty:
                prev_close = float(prev_df["Close"].iloc[-1])
                today_open = float(curr_df["Open"].iloc[0])
                gap_pct = (today_open - prev_close) / max(1e-6, prev_close)
                if abs(gap_pct) >= 0.006:
                    if gap_pct > 0:
                        is_cont = c[-1] >= today_open
                        patterns.append(PatternDetection(
                            name="GAP_UP_CONTINUATION" if is_cont else "GAP_UP_FILL",
                            direction="BULLISH" if is_cont else "BEARISH",
                            confidence=72,
                            trigger_price=round(today_open, 2),
                            target_price=round(today_open * 1.015 if is_cont else prev_close, 2),
                            stop_price=round(prev_close if is_cont else float(curr_df["High"].max()), 2),
                            start_idx=max(0, len(df) - len(curr_df)),
                            end_idx=len(df) - 1,
                            note=f"Gap up {gap_pct*100:+.2f}% ({'holding above open' if is_cont else 'filling toward prev close'})",
                        ))
                    else:
                        is_cont = c[-1] <= today_open
                        patterns.append(PatternDetection(
                            name="GAP_DOWN_CONTINUATION" if is_cont else "GAP_DOWN_FILL",
                            direction="BEARISH" if is_cont else "BULLISH",
                            confidence=72,
                            trigger_price=round(today_open, 2),
                            target_price=round(max(0.5, today_open * 0.985) if is_cont else prev_close, 2),
                            stop_price=round(prev_close if is_cont else float(curr_df["Low"].min()), 2),
                            start_idx=max(0, len(df) - len(curr_df)),
                            end_idx=len(df) - 1,
                            note=f"Gap down {gap_pct*100:+.2f}% ({'extending lower' if is_cont else 'filling toward prev close'})",
                        ))

        return patterns

    def analyze_df(self, symbol: str, df_5m: pd.DataFrame, orb_high: float = 0.0, orb_low: float = 0.0) -> AgentResult:
        found = self.detect_patterns(df_5m, orb_high=orb_high, orb_low=orb_low)
        if not found:
            return self.build_result(
                symbol=symbol,
                confidence=42,
                bias="NEUTRAL",
                summary=f"No active high-conviction patterns on {symbol} 5m chart.",
                reasons=["Price inside neutral consolidation without clean pattern trigger."],
                data={"patterns": []},
            )

        bull_w = sum(p.confidence for p in found if p.direction == "BULLISH")
        bear_w = sum(p.confidence for p in found if p.direction == "BEARISH")
        bias = "BULLISH" if bull_w > bear_w else ("BEARISH" if bear_w > bull_w else "NEUTRAL")
        top_p = max(found, key=lambda p: p.confidence)
        conf = min(95, max(top_p.confidence, int(55 + abs(bull_w - bear_w) * 0.15)))

        return self.build_result(
            symbol=symbol,
            confidence=conf,
            bias=bias,
            summary=f"{symbol} Patterns={len(found)} ({top_p.name} {top_p.direction}, conf={conf})",
            reasons=[f"{p.name} ({p.direction}, {p.confidence}%): {p.note}" for p in found[:5]],
            data={"patterns": [p.to_dict() for p in found]},
        )

    def analyze(self, symbol: str, orb_high: float = 0.0, orb_low: float = 0.0) -> AgentResult:
        df_5m = self.market.get_ohlcv(symbol, interval="5m", period="5d")
        return self.analyze_df(symbol, df_5m, orb_high=orb_high, orb_low=orb_low)
