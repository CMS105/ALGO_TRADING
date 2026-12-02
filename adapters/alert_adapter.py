"""
adapters/alert_adapter.py — Free Alert Adapters for Telegram Bot API & WhatsApp
(CallMeBot free personal webhook or Meta WhatsApp Cloud API).
Every dispatched alert is also persisted into SQLite alert_history.
"""

import urllib.parse
from typing import Any, Dict, Optional
import requests
from loguru import logger

from adapters.base import AlertAdapter
from config import AlertConfig
from core.storage import AssistantStorage


class TelegramAlertAdapter(AlertAdapter):
    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.cfg = cfg
        self.storage = storage

    def send_message(self, text: str, symbol: str = "") -> Dict[str, Any]:
        token = self.cfg.TELEGRAM_BOT_TOKEN.strip()
        chat_id = self.cfg.TELEGRAM_CHAT_ID.strip()
        if not token or not chat_id:
            note = "Telegram credentials not configured (.env TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID); logged locally."
            if self.storage:
                self.storage.log_alert("TELEGRAM", symbol, text, False, note)
            return {"ok": True, "delivered": False, "channel": "TELEGRAM", "note": note}

        try:
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            resp = requests.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}, timeout=6)
            ok = resp.status_code == 200
            note = "Sent via Telegram Bot API" if ok else f"Telegram HTTP {resp.status_code}"
            if self.storage:
                self.storage.log_alert("TELEGRAM", symbol, text, ok, note)
            return {"ok": ok, "delivered": ok, "channel": "TELEGRAM", "note": note}
        except Exception as exc:
            note = f"Telegram error: {exc}"
            logger.warning(note)
            if self.storage:
                self.storage.log_alert("TELEGRAM", symbol, text, False, note)
            return {"ok": False, "delivered": False, "channel": "TELEGRAM", "note": note}


class WhatsAppAlertAdapter(AlertAdapter):
    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.cfg = cfg
        self.storage = storage

    def send_message(self, text: str, symbol: str = "") -> Dict[str, Any]:
        provider = self.cfg.WHATSAPP_PROVIDER.strip().upper()
        if provider == "CALLMEBOT" and self.cfg.WHATSAPP_PHONE and self.cfg.WHATSAPP_API_KEY:
            try:
                msg_q = urllib.parse.quote_plus(text)
                url = (
                    f"https://api.callmebot.com/whatsapp.php"
                    f"?phone={self.cfg.WHATSAPP_PHONE}&text={msg_q}&apikey={self.cfg.WHATSAPP_API_KEY}"
                )
                resp = requests.get(url, timeout=8)
                ok = resp.status_code == 200
                note = "Sent via CallMeBot WhatsApp" if ok else f"CallMeBot HTTP {resp.status_code}"
                if self.storage:
                    self.storage.log_alert("WHATSAPP", symbol, text, ok, note)
                return {"ok": ok, "delivered": ok, "channel": "WHATSAPP", "note": note}
            except Exception as exc:
                note = f"WhatsApp CallMeBot error: {exc}"
                if self.storage:
                    self.storage.log_alert("WHATSAPP", symbol, text, False, note)
                return {"ok": False, "delivered": False, "channel": "WHATSAPP", "note": note}

        if provider == "META_CLOUD" and self.cfg.WHATSAPP_CLOUD_TOKEN and self.cfg.WHATSAPP_PHONE_NUMBER_ID and self.cfg.WHATSAPP_PHONE:
            try:
                url = f"https://graph.facebook.com/v19.0/{self.cfg.WHATSAPP_PHONE_NUMBER_ID}/messages"
                headers = {"Authorization": f"Bearer {self.cfg.WHATSAPP_CLOUD_TOKEN}", "Content-Type": "application/json"}
                payload = {
                    "messaging_product": "whatsapp",
                    "to": self.cfg.WHATSAPP_PHONE,
                    "type": "text",
                    "text": {"body": text},
                }
                resp = requests.post(url, headers=headers, json=payload, timeout=8)
                ok = resp.status_code in (200, 201)
                note = "Sent via Meta Cloud API" if ok else f"Meta HTTP {resp.status_code}"
                if self.storage:
                    self.storage.log_alert("WHATSAPP", symbol, text, ok, note)
                return {"ok": ok, "delivered": ok, "channel": "WHATSAPP", "note": note}
            except Exception as exc:
                note = f"WhatsApp Cloud error: {exc}"
                if self.storage:
                    self.storage.log_alert("WHATSAPP", symbol, text, False, note)
                return {"ok": False, "delivered": False, "channel": "WHATSAPP", "note": note}

        note = "WhatsApp alert not configured (.env WHATSAPP_PROVIDER); logged locally."
        if self.storage:
            self.storage.log_alert("WHATSAPP", symbol, text, False, note)
        return {"ok": True, "delivered": False, "channel": "WHATSAPP", "note": note}


class AlertDispatcher:
    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.telegram = TelegramAlertAdapter(cfg, storage)
        self.whatsapp = WhatsAppAlertAdapter(cfg, storage)

    def broadcast(self, text: str, symbol: str = "", channels: Optional[list[str]] = None) -> list[Dict[str, Any]]:
        targets = [c.upper() for c in (channels or ["TELEGRAM", "WHATSAPP"])]
        outcomes = []
        if "TELEGRAM" in targets:
            outcomes.append(self.telegram.send_message(text, symbol))
        if "WHATSAPP" in targets:
            outcomes.append(self.whatsapp.send_message(text, symbol))
        return outcomes
