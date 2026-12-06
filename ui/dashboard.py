"""
ui/dashboard.py
NSE Quant Pair Ladder — Terminal Dashboard

Inspired by the retrovaliks/polymarket-btc-5min-trading-bot visual style.
Features:
  • Animated spinning globe (ball) + live progress bar
  • 5-panel split layout (Header / Market / Ladder / Signals / Logs)
  • Color-coded order book depth with bid/ask heatmap
  • Live PnL ticker with win-rate ring
  • Bayesian decision badge (HOLD / DUMP / FLAT)
  • Real-time animated status bar at bottom
"""

import time
import random
import datetime
from typing import List, Optional
from rich.console import Console, Group
from rich.layout import Layout
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.columns import Columns
from rich.align import Align
from rich.rule import Rule
from rich.progress import (
    Progress, SpinnerColumn, TextColumn, BarColumn,
    MofNCompleteColumn, TimeElapsedColumn, TaskProgressColumn
)
from rich.live import Live
from rich.style import Style
from rich import box

from data.market_feed import MarketSnapshot, OrderBook
from strategy.pair_ladder import PairExecution, ResidualDecision
from strategy.indicators import IndicatorResult
from risk.manager import RiskState


console = Console()

# ── Colour Palette (Retro-Valix inspired dark terminal) ──────────────
NEON_GREEN = "bright_green"
NEON_CYAN = "bright_cyan"
NEON_YELLOW = "yellow"
NEON_RED = "bright_red"
NEON_MAGENTA = "magenta"
NEON_BLUE = "blue"
DIM = "dim white"
GOLD = "dark_orange"
BORDER_STYLE_MAIN = "bright_blue"
BORDER_STYLE_WARN = "yellow"
BORDER_STYLE_CRIT = "bright_red"
BORDER_STYLE_OK = "bright_green"


def _make_header(mode: str = "SIMULATION") -> Panel:
    mode_style = "green" if mode == "SIMULATION" else "bright_red"
    now = datetime.datetime.now().strftime("%H:%M:%S")
    title = Text()
    title.append("  ⚡  ", style="yellow")
    title.append("NSE INTRADAY QUANT PAIR LADDER", style="bold bright_cyan")
    title.append("  ⚡  ", style="yellow")
    title.append(f"  [{mode}]", style=f"bold {mode_style}")
    title.append(f"  🕐 {now}", style=DIM)
    return Panel(Align.center(title), style=BORDER_STYLE_MAIN, box=box.DOUBLE_EDGE, height=3)


def _make_market_panel(snap: MarketSnapshot) -> Panel:
    """Live market data: Spot, VIX, Change."""
    table = Table(box=box.SIMPLE, expand=True, show_header=False, padding=(0, 1))
    table.add_column(justify="left", style=DIM, no_wrap=True)
    table.add_column(justify="right", style="bold white", no_wrap=True)

    chg_style = NEON_GREEN if snap.nifty_change >= 0 else NEON_RED
    chg_sym = "▲" if snap.nifty_change >= 0 else "▼"

    table.add_row("NIFTY 50", f"[bold white]{snap.nifty_spot:,.2f}[/bold white]")
    table.add_row("Change",
        f"[{chg_style}]{chg_sym} {snap.nifty_change:+.2f} ({snap.nifty_change_pct:+.2f}%)[/{chg_style}]")
    table.add_row("India VIX",
        f"[{'green' if snap.india_vix < 18 else 'yellow' if snap.india_vix < 25 else 'red'}]{snap.india_vix:.2f}[/]")
    table.add_row("Session",
        "[bold green]OPEN[/bold green]" if _is_market_open() else "[bold yellow]AFTER-HRS[/bold yellow]")
    table.add_row("Tick Time", f"[dim]{snap.timestamp.strftime('%H:%M:%S.%f')[:-3]}[/dim]")

    return Panel(table, title="[bold]📡 MARKET FEED[/bold]", border_style=BORDER_STYLE_MAIN, box=box.ROUNDED)


def _make_orderbook_panel(ob: Optional[OrderBook], title: str, is_ce: bool) -> Panel:
    """Colour-coded Level-2 order book with depth bars."""
    if ob is None:
        return Panel(Text("No data", style=DIM), title=title, border_style=BORDER_STYLE_MAIN)

    table = Table(box=box.SIMPLE, expand=True, show_header=True, padding=(0, 1))
    table.add_column("Price₹", justify="right", style="bold white", no_wrap=True)
    table.add_column("Qty", justify="right", style=DIM, no_wrap=True)
    table.add_column("Depth", justify="left", no_wrap=True)

    # Asks (sellers) — top of book, red
    asks = sorted(ob.asks, key=lambda x: x.price)[:4]
    bids = sorted(ob.bids, key=lambda x: x.price, reverse=True)[:4]
    max_q = max((a.quantity for a in asks + bids), default=1)

    for ask in reversed(asks):
        bar_len = max(1, int((ask.quantity / max_q) * 7))
        bar = "█" * bar_len
        table.add_row(
            f"[bright_red]{ask.price:.2f}[/bright_red]",
            f"[red]{ask.quantity}[/red]",
            f"[red]{bar}[/red]"
        )

    # Spread separator
    spread = ob.spread or 0
    table.add_row(f"[dim]{spread:.2f}[/dim]", "[dim]sprd[/dim]", "[dim]───────[/dim]")

    # Bids (buyers) — green
    for bid in bids:
        bar_len = max(1, int((bid.quantity / max_q) * 7))
        bar = "█" * bar_len
        table.add_row(
            f"[bright_green]{bid.price:.2f}[/bright_green]",
            f"[green]{bid.quantity}[/green]",
            f"[green]{bar}[/green]"
        )

    border = BORDER_STYLE_OK if is_ce else BORDER_STYLE_CRIT
    return Panel(table, title=f"[bold]{title}[/bold]", border_style=border, box=box.ROUNDED)


def _make_pair_ladder_panel(pair: Optional[PairExecution]) -> Panel:
    """
    Visual pair ladder rungs — the "ladder" display showing which
    levels were swept and which were rejected.
    """
    if pair is None:
        waiting = Text("Scanning order books...", style=DIM, justify="center")
        return Panel(Align.center(waiting, vertical="middle"), title="[bold]🪜 PAIR LADDER[/bold]",
                     border_style=BORDER_STYLE_WARN, box=box.ROUNDED)

    lines = Text()

    lines.append("  ┌───────────────────────────────────────────────────┐\n", style=DIM)
    if pair.rungs:
        for r in pair.rungs:
            lines.append(f"  │ Rung {r.rung_num:02d} ", style=DIM)
            lines.append(f"PE ₹{r.opp_price:5.2f} ", style="white")
            lines.append(f"→ Pair ₹{r.pair_cost:5.2f} ", style="bold white")
            if r.status == "MATCHED":
                edge = max(0.0, 50.0 - r.pair_cost)
                lines.append(f"[✓ {r.lots_matched}L +₹{edge:.2f}]", style=NEON_GREEN)
            else:
                lines.append("[✗ >CAP SKIPPED]", style=NEON_RED)
            lines.append("\n")
    lines.append("  └───────────────────────────────────────────────────┘\n", style=DIM)
    lines.append(f"  Matched: ", style=DIM)
    lines.append(f"{pair.matched_lots}L", style=f"bold {NEON_GREEN}")
    lines.append("   Avg Pair: ", style=DIM)
    lines.append(f"₹{pair.avg_pair_cost:.2f}", style="bold white")
    lines.append("   Residual: ", style=DIM)
    lines.append(f"{pair.residual_lots}L\n", style=f"bold {NEON_YELLOW}")
    lines.append("  Locked Profit: ", style=DIM)
    lines.append(f"+₹{pair.total_locked_profit:,.2f}", style=f"bold {NEON_GREEN}")

    return Panel(lines, title="[bold]🪜 PAIR LADDER EXECUTION[/bold]",
                 border_style=BORDER_STYLE_OK, box=box.ROUNDED)


def _make_signal_panel(ind: Optional[IndicatorResult]) -> Panel:
    """Indicator confluence signal panel."""
    if ind is None:
        return Panel(Text("Warming up indicators (needs 25 candles)...", style=DIM),
                     title="[bold]🧠 SIGNAL ENGINE[/bold]", border_style=BORDER_STYLE_WARN, box=box.ROUNDED)

    sig_color = NEON_GREEN if ind.signal == 1 else (NEON_RED if ind.signal == -1 else NEON_YELLOW)
    sig_label = "▲ BUY CE" if ind.signal == 1 else ("▼ BUY PE" if ind.signal == -1 else "◉ NEUTRAL")
    header_badge = Text(f" {sig_label}  •  {ind.signal_reason}", style=f"bold {sig_color}")

    table = Table(box=box.SIMPLE, expand=True, show_header=False, padding=(0, 1))
    table.add_column(style=DIM, no_wrap=True)
    table.add_column(justify="right", style="bold white", no_wrap=True)
    table.add_column(justify="right", no_wrap=True)

    def chk(cond: bool) -> str:
        return "[green]✓[/green]" if cond else "[red]✗[/red]"

    table.add_row("VWAP",       f"{ind.vwap:,.2f}",                      chk(ind.close > ind.vwap))
    table.add_row("EMA 9/21",   f"{ind.ema_fast:,.1f} / {ind.ema_slow:,.1f}", chk(ind.ema_fast > ind.ema_slow))
    table.add_row("Supertrend", f"{ind.supertrend:,.2f}",                chk(ind.supertrend_direction == 1))
    table.add_row("RSI (14)",   f"{ind.rsi:.1f}  (ATR {ind.atr:.1f})",   chk(ind.rsi > 50))
    table.add_row("Volume",     "SURGE" if ind.volume_ok else "NORMAL",  chk(ind.volume_ok))
    if ind.orb_high:
        table.add_row("ORB H / L", f"{ind.orb_high:,.1f} / {ind.orb_low:,.1f}", chk(ind.close > ind.orb_high))

    return Panel(
        Group(header_badge, table),
        title="[bold]🧠 SIGNAL FUSION ENGINE[/bold]",
        border_style=sig_color, box=box.ROUNDED
    )


def _make_bayesian_panel(decision: Optional[ResidualDecision]) -> Panel:
    """Bayesian shrinkage residual decision badge."""
    if decision is None:
        return Panel(Align.center(Text("No residual position.", style=DIM), vertical="middle"),
                     title="[bold]📊 BAYESIAN RESIDUAL[/bold]",
                     border_style=BORDER_STYLE_MAIN, box=box.ROUNDED)

    badge = Text(f" ► {decision.action}  •  {decision.reason}", style=f"bold {decision.action_color}")

    table = Table(box=box.SIMPLE, show_header=False, expand=True, padding=(0, 1))
    table.add_column(style=DIM, no_wrap=True)
    table.add_column(justify="right", style="bold white", no_wrap=True)

    table.add_row("Residual / Entry", f"{decision.residual_lots}L @ ₹{decision.entry_premium:.2f}")
    table.add_row("Market Bid",       f"₹{decision.current_bid:.2f}")
    table.add_row("Shrunk Prob",      f"{decision.shrunk_probability*100:.1f}%")
    table.add_row("Expected Value",   f"₹{decision.expected_value:.2f}")

    border = BORDER_STYLE_OK if decision.action == "HOLD" else (
        BORDER_STYLE_CRIT if decision.action == "DUMP" else "cyan"
    )
    return Panel(
        Group(badge, table),
        title="[bold]📊 BAYESIAN RESIDUAL MANAGER[/bold]",
        border_style=border, box=box.ROUNDED
    )


def _make_risk_panel(risk: RiskState) -> Panel:
    """Daily PnL, win rate, circuit status."""
    table = Table(box=box.SIMPLE, show_header=False, expand=True, padding=(0, 1))
    table.add_column(style=DIM, no_wrap=True)
    table.add_column(justify="right", style="bold white", no_wrap=True)

    pnl_style = NEON_GREEN if risk.daily_pnl >= 0 else NEON_RED
    table.add_row("Daily PnL",  f"[{pnl_style}]₹{risk.daily_pnl:+,.2f}[/{pnl_style}]")
    table.add_row("Trades",     str(risk.total_trades_today))
    table.add_row("Win Rate",   f"[green]{risk.win_rate:.1f}%[/green] ({risk.wins}W/{risk.losses}L)")
    table.add_row("Open Legs",  str(risk.open_positions))
    table.add_row("Status",
        "[bold red]⛔ CIRCUIT[/bold red]" if risk.circuit_broken
        else "[bold yellow]🏆 TARGET[/bold yellow]" if risk.profit_target_hit
        else "[bold green]● ACTIVE[/bold green]"
    )
    return Panel(table, title="[bold]💰 RISK & PnL[/bold]", border_style=BORDER_STYLE_MAIN, box=box.ROUNDED)


def _make_log_panel(logs: List[str]) -> Panel:
    """Scrolling execution log."""
    text = Text()
    for entry in logs[-12:]:  # Show last 12 lines
        if "[TRADE]" in entry or "[ORDER]" in entry:
            text.append(f"{entry}\n", style=NEON_CYAN)
        elif "[RISK]" in entry or "CIRCUIT" in entry or "DUMP" in entry:
            text.append(f"{entry}\n", style=NEON_RED)
        elif "[SIGNAL]" in entry or "BUY" in entry:
            text.append(f"{entry}\n", style=NEON_GREEN)
        elif "[HOLD]" in entry or "LOCKED" in entry:
            text.append(f"{entry}\n", style=NEON_YELLOW)
        else:
            text.append(f"{entry}\n", style=DIM)

    return Panel(text, title="[bold]📋 EXECUTION LOG[/bold]",
                 border_style=BORDER_STYLE_MAIN, box=box.ROUNDED)


def _is_market_open() -> bool:
    from core.market_calendar import default_market_calendar
    return bool(default_market_calendar.evaluate_exchange("NSE").get("is_open", False))


def _make_progress_bar() -> Progress:
    """The animated spinning globe (ball) progress tracker."""
    return Progress(
        SpinnerColumn(spinner_name="earth", style="bold yellow"),
        TextColumn("[bold cyan]{task.description}"),
        BarColumn(bar_width=30, complete_style="bright_green", finished_style="green"),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        expand=True,
    )


class QuantDashboard:
    """
    Main dashboard controller.
    Call .build_layout() on each tick to get the full Rich renderable.
    """

    def __init__(self):
        self._logs: List[str] = []
        self._tick = 0
        self.progress = _make_progress_bar()
        self._task = self.progress.add_task("Engine Initialising...", total=100)

    def add_log(self, msg: str):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self._logs.append(f"[{ts}] {msg}")
        if len(self._logs) > 200:
            self._logs.pop(0)

    def tick(self, description: str = "Scanning order books..."):
        self._tick += 1
        completed = self._tick % 101
        self.progress.update(self._task, completed=completed, description=description)

    def build_layout(
        self,
        snap: Optional[MarketSnapshot] = None,
        pair: Optional[PairExecution] = None,
        decision: Optional[ResidualDecision] = None,
        indicators: Optional[IndicatorResult] = None,
        risk: Optional[RiskState] = None,
        mode: str = "SIMULATION",
    ) -> Layout:

        layout = Layout()

        # ── Overall structure ───────────────────────────────
        layout.split_column(
            Layout(name="header", size=3),
            Layout(name="body", ratio=1),
            Layout(name="progress_bar", size=3),
            Layout(name="footer", size=3),
        )

        # ── Body: 3 columns ─────────────────────────────────
        layout["body"].split_row(
            Layout(name="left",   ratio=26),
            Layout(name="center", ratio=42),
            Layout(name="right",  ratio=32),
        )

        # ── Left: Market + Risk ──────────────────────────────
        layout["left"].split_column(
            Layout(name="market", ratio=2),
            Layout(name="risk",   ratio=2),
        )

        # ── Center: Order books + Pair Ladder ───────────────
        layout["center"].split_column(
            Layout(name="books",  ratio=22),
            Layout(name="ladder", ratio=17),
        )
        layout["center"]["books"].split_row(
            Layout(name="ce_book"),
            Layout(name="pe_book"),
        )

        # ── Right: Signals + Bayesian + Logs ────────────────
        layout["right"].split_column(
            Layout(name="signals",  ratio=13),
            Layout(name="bayesian", ratio=10),
            Layout(name="logs",     ratio=16),
        )

        # ── Populate panels ─────────────────────────────────
        layout["header"].update(_make_header(mode))

        if snap:
            layout["market"].update(_make_market_panel(snap))
            ce_ob = snap.orderbooks.get("CE")
            pe_ob = snap.orderbooks.get("PE")
            layout["ce_book"].update(_make_orderbook_panel(ce_ob, "📈 CALL (CE) BOOK", True))
            layout["pe_book"].update(_make_orderbook_panel(pe_ob, "📉 PUT (PE) BOOK", False))
        else:
            layout["market"].update(Panel(Text("Connecting to feed...", style=DIM),
                                          title="📡 MARKET FEED", border_style=BORDER_STYLE_MAIN))
            layout["ce_book"].update(Panel(Text("...", style=DIM), border_style=BORDER_STYLE_MAIN))
            layout["pe_book"].update(Panel(Text("...", style=DIM), border_style=BORDER_STYLE_MAIN))

        layout["ladder"].update(_make_pair_ladder_panel(pair))
        layout["signals"].update(_make_signal_panel(indicators))
        layout["bayesian"].update(_make_bayesian_panel(decision))
        layout["logs"].update(_make_log_panel(self._logs))

        if risk:
            layout["risk"].update(_make_risk_panel(risk))
        else:
            layout["risk"].update(Panel(Text("Waiting...", style=DIM),
                                        title="💰 RISK & PnL", border_style=BORDER_STYLE_MAIN))

        # ── Progress bar / spinner ───────────────────────────
        layout["progress_bar"].update(Panel(self.progress, border_style=BORDER_STYLE_MAIN, box=box.SIMPLE))

        # ── Footer ──────────────────────────────────────────
        footer_text = Text()
        footer_text.append("  🇮🇳 NSE QUANT PAIR LADDER", style="bold cyan")
        footer_text.append(" | Pair Ladder + Bayesian Shrinkage | ", style=DIM)
        footer_text.append("Paper Trading Mode (Not Financial Advice)", style="bold yellow")
        footer_text.append(" | Ctrl+C to exit  ", style=DIM)
        layout["footer"].update(Panel(Align.center(footer_text), border_style=BORDER_STYLE_MAIN,
                                      box=box.SIMPLE, height=3))

        return layout
