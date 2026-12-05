"""
adapters/alert_adapter.py — Free Alert Adapters for iPhone Push (ntfy.sh),
Telegram Bot API (push + interactive two-way polling), & WhatsApp (CallMeBot / Meta Cloud).
Every dispatched alert is also persisted into SQLite alert_history.
"""

import threading
import time
import urllib.parse
from typing import Any, Callable, Dict, Optional
import requests
from loguru import logger

from adapters.base import AlertAdapter
from config import AlertConfig
from core.storage import AssistantStorage


def _ascii_header(value: str, limit: int = 120) -> str:
    """Sanitize HTTP header values to pure ASCII (prevents latin-1 UnicodeEncodeError on symbols like ₹)."""
    cleaned = " ".join((value or "DHANVIX BY CMS Alert").replace("₹", "Rs.").split())
    ascii_only = cleaned.encode("ascii", "ignore").decode("ascii").strip() or "DHANVIX BY CMS Alert"
    return ascii_only[:limit]


class NtfyPushAdapter(AlertAdapter):
    """Zero-cost instant iPhone & Android push notifications via the free ntfy app."""

    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.cfg = cfg
        self.storage = storage
        self._cooldown_until: float = 0.0

    def send_message(
        self,
        text: str,
        symbol: str = "",
        title: str = "DHANVIX BY CMS Alert",
        priority: str = "default",
    ) -> Dict[str, Any]:
        topic = (self.cfg.NTFY_TOPIC or "").strip().lstrip("/")
        if not topic:
            note = "ntfy topic not configured (.env NTFY_TOPIC); logged locally."
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, False, note)
            return {"ok": True, "delivered": False, "channel": "NTFY", "note": note}

        now = time.time()
        if now < self._cooldown_until:
            rem = max(1, int(round(self._cooldown_until - now)))
            note = f"ntfy cooldown active ({rem}s remaining after HTTP 429)"
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, False, note)
            return {"ok": False, "delivered": False, "channel": "NTFY", "note": note}

        server = (self.cfg.NTFY_SERVER or "https://ntfy.sh").rstrip("/")
        url = f"{server}/{topic}"
        headers = {
            "Title": _ascii_header(title, 120),
            "Priority": priority if priority in ("min", "low", "default", "high", "urgent") else "default",
            "Tags": "rotating_light" if priority == "urgent" else "chart_with_upwards_trend",
        }
        if (self.cfg.RENDER_PUBLIC_URL or "").strip():
            headers["Click"] = self.cfg.RENDER_PUBLIC_URL.strip()

        try:
            resp = requests.post(url, data=text.encode("utf-8"), headers=headers, timeout=6)
            ok = resp.status_code in (200, 201, 204)
            if ok:
                self._cooldown_until = 0.0
                note = f"Pushed to ntfy ({topic})"
            elif resp.status_code == 429:
                try:
                    retry_sec = int(float(resp.headers.get("Retry-After", "60") or "60"))
                except Exception:
                    retry_sec = 60
                retry_sec = max(15, min(300, retry_sec))
                self._cooldown_until = time.time() + retry_sec
                note = f"ntfy HTTP 429 rate-limited (cooldown {retry_sec}s)"
            else:
                snippet = (resp.text or "").strip().replace("\n", " ")[:80]
                note = f"ntfy HTTP {resp.status_code}: {snippet}" if snippet else f"ntfy HTTP {resp.status_code}"
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, ok, note)
            return {"ok": ok, "delivered": ok, "channel": "NTFY", "note": note}
        except Exception as exc:
            note = f"ntfy error: {exc}"
            logger.warning(note)
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, False, note)
            return {"ok": False, "delivered": False, "channel": "NTFY", "note": note}


class TelegramAlertAdapter(AlertAdapter):
    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.cfg = cfg
        self.storage = storage

    def _chat_ids(self) -> list[str]:
        if hasattr(self.cfg, "all_telegram_chat_ids"):
            return self.cfg.all_telegram_chat_ids()
        raw = [getattr(self.cfg, k, "") for k in ("TELEGRAM_CHAT_ID", "TELEGRAM_CHAT_ID2", "TELEGRAM_CHAT_ID3", "TELEGRAM_CHAT_IDS")]
        out, seen = [], set()
        for chunk in raw:
            for item in str(chunk or "").replace(";", ",").replace(" ", ",").split(","):
                cid = item.strip()
                if cid and cid not in seen:
                    seen.add(cid)
                    out.append(cid)
        return out

    def send_message(self, text: str, symbol: str = "") -> Dict[str, Any]:
        token = self.cfg.TELEGRAM_BOT_TOKEN.strip()
        chat_ids = self._chat_ids()
        if not token or not chat_ids:
            note = "Telegram credentials not configured (.env TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID); logged locally."
            if self.storage:
                self.storage.log_alert("TELEGRAM", symbol, text, False, note)
            return {"ok": True, "delivered": False, "channel": "TELEGRAM", "note": note}

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        sent_to: list[str] = []
        errors: list[str] = []
        payload_text = text[:4096]
        for cid in chat_ids:
            try:
                # Send plain UTF-8 text: legacy Markdown rejects underscores & brackets with HTTP 400
                resp = requests.post(url, json={"chat_id": cid, "text": payload_text}, timeout=6)
                if resp.status_code == 200:
                    sent_to.append(cid)
                else:
                    desc = ""
                    try:
                        desc = str((resp.json() or {}).get("description") or "").strip()
                    except Exception:
                        desc = (resp.text or "").strip()[:100]
                    errors.append(f"HTTP {resp.status_code}" + (f": {desc}" if desc else ""))
            except Exception as exc:
                errors.append(f"error: {exc}")

        ok = len(sent_to) > 0
        total = len(chat_ids)
        if len(sent_to) == total:
            note = "Sent via Telegram Bot API" if total == 1 else f"Sent via Telegram Bot API ({total} recipients)"
        elif sent_to:
            note = f"Sent to {len(sent_to)}/{total} Telegram chats ({'; '.join(errors)})"
        else:
            note = f"Telegram {errors[0]}" if total == 1 and errors else f"Telegram failed ({'; '.join(errors)})"
            if not ok:
                logger.warning(note)

        if self.storage:
            self.storage.log_alert("TELEGRAM", symbol, text, ok, note)
        return {"ok": ok, "delivered": ok, "channel": "TELEGRAM", "note": note}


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
        self.cfg = cfg
        self.ntfy = NtfyPushAdapter(cfg, storage)
        self.telegram = TelegramAlertAdapter(cfg, storage)
        self.whatsapp = WhatsAppAlertAdapter(cfg, storage)
        self._bot_thread: Optional[threading.Thread] = None
        self._bot_running = False

    def channel_status(self) -> Dict[str, Any]:
        tg_ids = self.telegram._chat_ids()
        return {
            "ntfy_configured": bool((self.cfg.NTFY_TOPIC or "").strip()),
            "ntfy_topic": (self.cfg.NTFY_TOPIC or "").strip() or None,
            "telegram_configured": bool((self.cfg.TELEGRAM_BOT_TOKEN or "").strip() and tg_ids),
            "telegram_recipients": len(tg_ids),
            "whatsapp_configured": False,
        }

    def broadcast(
        self,
        text: str,
        symbol: str = "",
        channels: Optional[list[str]] = None,
        title: str = "DHANVIX BY CMS Signal",
        priority: str = "default",
    ) -> list[Dict[str, Any]]:
        raw_targets = [c.upper() for c in (channels or ["NTFY", "TELEGRAM"])]
        targets = []
        for t in raw_targets:
            if t == "ALL":
                targets.extend(["NTFY", "TELEGRAM"])
            else:
                targets.append(t)
        seen = []
        for t in targets:
            if t not in seen:
                seen.append(t)

        outcomes = []
        if "NTFY" in seen:
            outcomes.append(self.ntfy.send_message(text, symbol=symbol, title=title, priority=priority))
        if "TELEGRAM" in seen:
            outcomes.append(self.telegram.send_message(text, symbol))
        if "WHATSAPP" in seen:
            outcomes.append(self.whatsapp.send_message(text, symbol))
        return outcomes

    def start_telegram_bot(self, query_handler: Callable[[str], str]):
        """Starts optional background long-polling listener when TELEGRAM_BOT_TOKEN is configured."""
        token = (self.cfg.TELEGRAM_BOT_TOKEN or "").strip()
        if not token or self._bot_running:
            return
        self._bot_running = True

        def _poll_loop():
            offset = 0
            allowed_chats = set(self.telegram._chat_ids())
            base_url = f"https://api.telegram.org/bot{token}"
            while self._bot_running:
                try:
                    resp = requests.get(
                        f"{base_url}/getUpdates",
                        params={"timeout": 25, "offset": offset},
                        timeout=30,
                    )
                    if resp.status_code == 409:
                        time.sleep(10)
                        continue
                    if resp.status_code != 200:
                        time.sleep(5)
                        continue
                    updates = (resp.json() or {}).get("result", [])
                    for upd in updates:
                        offset = max(offset, int(upd["update_id"]) + 1)
                        msg = upd.get("message") or upd.get("edited_message") or {}
                        chat_id = str((msg.get("chat") or {}).get("id") or "")
                        txt = (msg.get("text") or "").strip()
                        if not txt or not chat_id:
                            continue
                        if allowed_chats and chat_id not in allowed_chats:
                            continue
                        try:
                            reply = query_handler(txt)
                        except Exception as q_exc:
                            reply = f"Error analyzing request: {q_exc}"
                        requests.post(
                            f"{base_url}/sendMessage",
                            json={"chat_id": chat_id, "text": reply[:4000]},
                            timeout=8,
                        )
                except Exception as exc:
                    logger.debug(f"Telegram bot poll retry: {exc}")
                    time.sleep(5)

        self._bot_thread = threading.Thread(target=_poll_loop, daemon=True, name="telegram-bot-poll")
        self._bot_thread.start()

    def stop_telegram_bot(self):
        self._bot_running = False
