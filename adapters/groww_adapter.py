"""
adapters/groww_adapter.py — Read-only Groww Broker Integration Adapter.

Uses the official `growwapi` Python SDK (GrowwAPI.get_access_token + GrowwAPI client).
Strictly READ-ONLY: no order placement, modification, or cancellation methods exist here.
Real broker holdings & positions are kept completely separate from DHANVIX paper/shadow trades.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.storage import now_ist_str


class GrowwBrokerAdapter:
    """Read-only adapter for Groww Trading API."""

    @staticmethod
    def _sdk_class():
        try:
            from growwapi import GrowwAPI
            return GrowwAPI
        except ImportError as exc:
            raise RuntimeError("Official 'growwapi' Python SDK is not installed.") from exc

    def authenticate(self, api_key: str, api_secret: str) -> str:
        """Exchange Groww API key + secret for a session access token."""
        key = str(api_key or "").strip()
        secret = str(api_secret or "").strip()
        if not key or not secret:
            raise ValueError("Both Groww API Key and API Secret are required.")
        GrowwAPI = self._sdk_class()
        token = GrowwAPI.get_access_token(api_key=key, secret=secret)
        if not token or not isinstance(token, str):
            raise RuntimeError("Groww authentication did not return a valid access token.")
        return token

    def test_connection(self, access_token: str) -> Dict[str, Any]:
        """Verify an access token by reading available margin details."""
        GrowwAPI = self._sdk_class()
        client = GrowwAPI(access_token)
        margin = client.get_available_margin_details(timeout=8)
        return {
            "ok": True,
            "checked_ist": now_ist_str(),
            "margin": margin if isinstance(margin, dict) else {},
        }

    def sync_account(self, access_token: str) -> Dict[str, Any]:
        """
        Fetch read-only margin/funds, holdings, and positions from Groww.
        Normalizes LONG/SHORT direction and keeps broker data strictly separate from paper trading.
        """
        GrowwAPI = self._sdk_class()
        client = GrowwAPI(access_token)

        margin_raw = client.get_available_margin_details(timeout=8) or {}
        holdings_raw = client.get_holdings_for_user(timeout=8) or []
        positions_raw = client.get_positions_for_user(timeout=8) or []

        if isinstance(holdings_raw, dict):
            holdings_raw = holdings_raw.get("holdings") or holdings_raw.get("data") or []
        if isinstance(positions_raw, dict):
            positions_raw = positions_raw.get("positions") or positions_raw.get("data") or []

        holdings: List[Dict[str, Any]] = []
        total_holdings_val = 0.0
        total_holdings_pnl = 0.0
        for h in holdings_raw:
            qty = float(h.get("quantity") or h.get("qty") or 0)
            avg_px = float(h.get("average_price") or h.get("avg_price") or 0.0)
            ltp = float(h.get("ltp") or h.get("last_price") or avg_px)
            curr_val = round(qty * ltp, 2)
            pnl = round((ltp - avg_px) * qty, 2)
            total_holdings_val += curr_val
            total_holdings_pnl += pnl
            holdings.append({
                "symbol": str(h.get("trading_symbol") or h.get("symbol") or "").upper(),
                "isin": str(h.get("isin") or ""),
                "quantity": qty,
                "average_price": round(avg_px, 2),
                "ltp": round(ltp, 2),
                "current_value": curr_val,
                "pnl": pnl,
            })

        positions: List[Dict[str, Any]] = []
        total_realized = 0.0
        total_unrealized = 0.0
        for p in positions_raw:
            net_qty = float(p.get("quantity") or p.get("net_quantity") or 0)
            direction = "SHORT" if net_qty < 0 else "LONG"
            qty_abs = abs(net_qty)
            avg_px = float(p.get("net_price") or p.get("average_price") or 0.0)
            ltp = float(p.get("ltp") or p.get("last_price") or avg_px)
            realized = float(p.get("realised_pnl") or p.get("realized_pnl") or 0.0)
            unrealized = float(p.get("unrealised_pnl") or p.get("unrealized_pnl") or ((ltp - avg_px) * net_qty))
            total_realized += realized
            total_unrealized += unrealized
            positions.append({
                "symbol": str(p.get("trading_symbol") or p.get("symbol") or "").upper(),
                "exchange": str(p.get("exchange") or "NSE").upper(),
                "product": str(p.get("product") or "CNC").upper(),
                "direction": direction,
                "quantity": qty_abs,
                "average_price": round(avg_px, 2),
                "ltp": round(ltp, 2),
                "realized_pnl": round(realized, 2),
                "unrealized_pnl": round(unrealized, 2),
            })

        available_funds = float(
            margin_raw.get("clear_cash")
            or margin_raw.get("available_cash")
            or margin_raw.get("net_cash_available")
            or 0.0
        )
        used_margin = float(margin_raw.get("margin_used") or margin_raw.get("utilized_margin") or 0.0)

        return {
            "read_only": True,
            "synced_ist": now_ist_str(),
            "funds": {
                "available_cash": round(available_funds, 2),
                "used_margin": round(used_margin, 2),
                "holdings_value": round(total_holdings_val, 2),
                "holdings_pnl": round(total_holdings_pnl, 2),
                "positions_realized_pnl": round(total_realized, 2),
                "positions_unrealized_pnl": round(total_unrealized, 2),
            },
            "holdings": holdings,
            "positions": positions,
        }
