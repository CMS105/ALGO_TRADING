"""
adapters/alert_adapter.py — Multi-channel notification architecture for DHANVIX:
  1. NtfyPushAdapter (zero-cost push notifications via ntfy)
  2. TelegramAlertAdapter (free Telegram Bot API + optional single-worker polling)
  3. WhatsAppAlertAdapter (Official Meta WhatsApp Business Platform Cloud API ONLY,
     disabled by default with strict ₹0 cost protection, allowlist, 24h window, and opt-out enforcement)

Supports deduplication, bounded retries, priority tiers, delivery-status logging, and webhook verification.
Never executes broker trades or purchases paid messaging automatically.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional
import requests
from loguru import logger

from adapters.base import AlertAdapter
from config import AlertConfig
from core.storage import AssistantStorage


WHATSAPP_TOP3_CATEGORIES = frozenset({"TOP3_STOCKS", "TOP3_PICKS", "TOP3_TEST"})


def _ascii_header(value: str, limit: int = 120) -> str:
    """Sanitize HTTP header values to pure ASCII (prevents latin-1 UnicodeEncodeError on ₹)."""
    cleaned = " ".join((value or "DHANVIX BY CMS Alert").replace("₹", "Rs.").split())
    ascii_only = cleaned.encode("ascii", "ignore").decode("ascii").strip() or "DHANVIX BY CMS Alert"
    return ascii_only[:limit]


def _make_dedup_key(channel: str, symbol: str, category: str, text: str, explicit_key: str = "") -> str:
    if explicit_key:
        return f"{channel.upper()}:{explicit_key.strip()[:120]}"
    digest = hashlib.sha256(f"{channel.upper()}|{symbol.upper()}|{category.upper()}|{text.strip()}".encode("utf-8")).hexdigest()[:24]
    return f"{channel.upper()}:{digest}"


def _post_with_retry(
    url: str,
    *,
    json_payload: Optional[Dict[str, Any]] = None,
    data_payload: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 6.0,
    max_retries: int = 2,
) -> requests.Response:
    """
    Execute HTTP POST with bounded retries ONLY on transient 5xx or network exceptions.
    Never retries HTTP 4xx client/rate-limit (e.g. 429) responses.
    """
    last_exc: Optional[Exception] = None
    attempts = 1 + max(0, int(max_retries))
    req_kwargs: Dict[str, Any] = {"timeout": timeout}
    if json_payload is not None:
        req_kwargs["json"] = json_payload
    if data_payload is not None:
        req_kwargs["data"] = data_payload
    if headers is not None:
        req_kwargs["headers"] = headers

    for i in range(attempts):
        try:
            resp = requests.post(url, **req_kwargs)
            if resp.status_code < 500 or i == attempts - 1:
                return resp
        except Exception as exc:
            last_exc = exc
            if i == attempts - 1:
                raise
        time.sleep(min(1.0, 0.2 * (2 ** i)))
    if last_exc:
        raise last_exc
    raise RuntimeError("Unexpected retry exit")


def _channel_state_from_logs(
    *,
    enabled: bool,
    configured: bool,
    recent_logs: List[Dict[str, Any]],
) -> str:
    if not enabled:
        return "DISABLED"
    if not configured:
        return "DISABLED"
    if not recent_logs:
        return "CONFIGURED"
    latest = recent_logs[0]
    d_st = str(latest.get("delivery_status") or "").upper()
    if latest.get("delivered"):
        if d_st in ("DELIVERED", "READ", "SENT"):
            return "OPERATIONAL" if d_st in ("DELIVERED", "READ") else "CONNECTED"
        return "CONNECTED"
    if d_st in ("RATE_LIMITED", "COOLDOWN"):
        return "RATE_LIMITED"
    note_low = str(latest.get("status_note") or "").lower()
    if d_st in ("DISABLED", "CONFIG_MISSING", "BLOCKED") or "blocked" in note_low or "not configured" in note_low:
        return "DISABLED" if d_st == "DISABLED" else "CONFIGURED"
    return "FAILED"


class NtfyPushAdapter(AlertAdapter):
    """Zero-cost instant iPhone & Android push notifications via the free ntfy app."""

    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.cfg = cfg
        self.storage = storage
        self._cooldown_until: float = 0.0
        self._mem_dedup: Dict[str, float] = {}

    def _is_duplicate(self, dedup_key: str) -> bool:
        ttl = int(getattr(self.cfg, "ALERT_DEDUP_TTL_SECONDS", 900) or 900)
        if ttl <= 0 or not dedup_key:
            return False
        now = time.time()
        if now < self._mem_dedup.get(dedup_key, 0.0):
            return True
        if self.storage and self.storage.get_recent_dedup_alert("NTFY", dedup_key, within_seconds=ttl):
            return True
        return False

    def send_message(
        self,
        text: str,
        symbol: str = "",
        title: str = "DHANVIX BY CMS Alert",
        priority: str = "default",
        category: str = "GENERAL",
        dedup_key: str = "",
        allow_duplicate: bool = False,
    ) -> Dict[str, Any]:
        if not getattr(self.cfg, "NTFY_ENABLED", True):
            note = "ntfy channel explicitly disabled (NTFY_ENABLED=false)."
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, False, note, category=category, priority=priority, delivery_status="DISABLED")
            return {"ok": True, "delivered": False, "blocked": True, "channel": "NTFY", "delivery_status": "DISABLED", "note": note}

        server = (self.cfg.NTFY_SERVER or "https://ntfy.sh").rstrip("/")
        raw_topic = (self.cfg.NTFY_TOPIC or "").strip()
        if raw_topic.startswith(("http://", "https://")):
            if raw_topic.startswith(server + "/"):
                raw_topic = raw_topic[len(server) + 1 :]
            else:
                raw_topic = raw_topic.rstrip("/").rsplit("/", 1)[-1]
        topic = raw_topic.strip("/")
        if not topic:
            note = "ntfy topic not configured (NTFY_TOPIC); logged locally."
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, False, note, category=category, priority=priority, delivery_status="CONFIG_MISSING")
            return {"ok": True, "delivered": False, "blocked": True, "channel": "NTFY", "delivery_status": "CONFIG_MISSING", "note": note}

        dkey = _make_dedup_key("NTFY", symbol, category, text, dedup_key)
        if not allow_duplicate and self._is_duplicate(dkey):
            note = "Deduplicated repeat ntfy alert within cooldown window."
            return {"ok": True, "delivered": False, "deduplicated": True, "channel": "NTFY", "delivery_status": "DEDUPLICATED", "note": note}

        now = time.time()
        if now < self._cooldown_until:
            rem = max(1, int(round(self._cooldown_until - now)))
            note = f"ntfy cooldown active ({rem}s remaining after HTTP 429)"
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, False, note, dedup_key=dkey, category=category, priority=priority, delivery_status="COOLDOWN")
            return {"ok": False, "delivered": False, "channel": "NTFY", "delivery_status": "COOLDOWN", "note": note}

        url = f"{server}/{topic}"
        headers = {
            "Title": _ascii_header(title, 120),
            "Priority": priority if priority in ("min", "low", "default", "high", "urgent") else "default",
            "Tags": "rotating_light" if priority == "urgent" else "chart_with_upwards_trend",
        }
        if (self.cfg.RENDER_PUBLIC_URL or "").strip():
            headers["Click"] = self.cfg.RENDER_PUBLIC_URL.strip()

        max_ret = int(getattr(self.cfg, "ALERT_MAX_RETRIES", 2) or 0)
        try:
            resp = _post_with_retry(url, data_payload=text.encode("utf-8"), headers=headers, timeout=6.0, max_retries=max_ret)
            ok = resp.status_code in (200, 201, 204)
            if ok:
                self._cooldown_until = 0.0
                ttl = int(getattr(self.cfg, "ALERT_DEDUP_TTL_SECONDS", 900) or 900)
                if ttl > 0:
                    self._mem_dedup[dkey] = time.time() + ttl
                note = "Pushed to ntfy channel"
                d_stat = "DELIVERED"
            elif resp.status_code == 429:
                try:
                    retry_sec = int(float(resp.headers.get("Retry-After", "60") or "60"))
                except Exception:
                    retry_sec = 60
                retry_sec = max(15, min(300, retry_sec))
                self._cooldown_until = time.time() + retry_sec
                note = f"ntfy HTTP 429 rate-limited (cooldown {retry_sec}s)"
                d_stat = "RATE_LIMITED"
            else:
                snippet = (resp.text or "").strip().replace("\n", " ")[:80]
                note = f"ntfy HTTP {resp.status_code}: {snippet}" if snippet else f"ntfy HTTP {resp.status_code}"
                if topic:
                    note = note.replace(topic, "<redacted>")
                d_stat = "FAILED"
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, ok, note, dedup_key=dkey, category=category, priority=priority, delivery_status=d_stat)
            return {"ok": ok, "delivered": ok, "channel": "NTFY", "delivery_status": d_stat, "note": note}
        except Exception as exc:
            note = f"ntfy error: {exc}"
            if topic:
                note = note.replace(topic, "<redacted>")
            logger.warning(note)
            if self.storage:
                self.storage.log_alert("NTFY", symbol, text, False, note, dedup_key=dkey, category=category, priority=priority, delivery_status="FAILED")
            return {"ok": False, "delivered": False, "channel": "NTFY", "delivery_status": "FAILED", "note": note}


class TelegramAlertAdapter(AlertAdapter):
    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.cfg = cfg
        self.storage = storage
        self._mem_dedup: Dict[str, float] = {}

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

    def _is_duplicate(self, dedup_key: str) -> bool:
        ttl = int(getattr(self.cfg, "ALERT_DEDUP_TTL_SECONDS", 900) or 900)
        if ttl <= 0 or not dedup_key:
            return False
        if time.time() < self._mem_dedup.get(dedup_key, 0.0):
            return True
        if self.storage and self.storage.get_recent_dedup_alert("TELEGRAM", dedup_key, within_seconds=ttl):
            return True
        return False

    def send_message(
        self,
        text: str,
        symbol: str = "",
        priority: str = "default",
        category: str = "GENERAL",
        dedup_key: str = "",
        allow_duplicate: bool = False,
    ) -> Dict[str, Any]:
        if not getattr(self.cfg, "TELEGRAM_ENABLED", True):
            note = "Telegram channel explicitly disabled (TELEGRAM_ENABLED=false)."
            if self.storage:
                self.storage.log_alert("TELEGRAM", symbol, text, False, note, category=category, priority=priority, delivery_status="DISABLED")
            return {"ok": True, "delivered": False, "blocked": True, "channel": "TELEGRAM", "delivery_status": "DISABLED", "note": note}

        token = self.cfg.TELEGRAM_BOT_TOKEN.strip()
        chat_ids = self._chat_ids()
        if not token or not chat_ids:
            note = "Telegram credentials not configured (TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID); logged locally."
            if self.storage:
                self.storage.log_alert("TELEGRAM", symbol, text, False, note, category=category, priority=priority, delivery_status="CONFIG_MISSING")
            return {"ok": True, "delivered": False, "blocked": True, "channel": "TELEGRAM", "delivery_status": "CONFIG_MISSING", "note": note}

        dkey = _make_dedup_key("TELEGRAM", symbol, category, text, dedup_key)
        if not allow_duplicate and self._is_duplicate(dkey):
            note = "Deduplicated repeat Telegram alert within cooldown window."
            return {"ok": True, "delivered": False, "deduplicated": True, "channel": "TELEGRAM", "delivery_status": "DEDUPLICATED", "note": note}

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        sent_to: list[str] = []
        errors: list[str] = []
        msg_ids: list[str] = []
        payload_text = text[:4096]
        max_ret = int(getattr(self.cfg, "ALERT_MAX_RETRIES", 2) or 0)

        for cid in chat_ids:
            try:
                resp = _post_with_retry(url, json_payload={"chat_id": cid, "text": payload_text}, timeout=6.0, max_retries=max_ret)
                if resp.status_code == 200:
                    sent_to.append(cid)
                    try:
                        mid = (resp.json() or {}).get("result", {}).get("message_id")
                        if mid is not None:
                            msg_ids.append(str(mid))
                    except Exception:
                        pass
                else:
                    desc = ""
                    try:
                        desc = str((resp.json() or {}).get("description") or "").strip()
                    except Exception:
                        desc = (resp.text or "").strip()[:100]
                    errors.append(f"HTTP {resp.status_code}" + (f": {desc}" if desc else ""))
            except Exception as exc:
                errors.append(f"error: {type(exc).__name__}")

        ok = len(sent_to) > 0
        total = len(chat_ids)
        if ok:
            ttl = int(getattr(self.cfg, "ALERT_DEDUP_TTL_SECONDS", 900) or 900)
            if ttl > 0:
                self._mem_dedup[dkey] = time.time() + ttl
        if len(sent_to) == total:
            note = "Sent via Telegram Bot API" if total == 1 else f"Sent via Telegram Bot API ({total} recipients)"
        elif sent_to:
            note = f"Sent to {len(sent_to)}/{total} Telegram chats ({'; '.join(errors)})"
        else:
            note = f"Telegram {errors[0]}" if total == 1 and errors else f"Telegram failed ({'; '.join(errors)})"
            if not ok:
                logger.warning(note)

        d_stat = "DELIVERED" if ok else "FAILED"
        if self.storage:
            self.storage.log_alert(
                "TELEGRAM",
                symbol,
                text,
                ok,
                note,
                dedup_key=dkey,
                category=category,
                priority=priority,
                provider_msg_id=",".join(msg_ids),
                delivery_status=d_stat,
            )
        return {"ok": ok, "delivered": ok, "channel": "TELEGRAM", "delivery_status": d_stat, "message_id": ",".join(msg_ids), "note": note}


class WhatsAppAlertAdapter(AlertAdapter):
    """
    Official Meta WhatsApp Business Platform Cloud API adapter ONLY.
    Enforces:
      - WHATSAPP_ENABLED=false safe default
      - E.164 recipient allowlist + user opt-in/opt-out respect
      - Per-minute rate limiting + deduplication
      - Strict ₹0 cost protection:
          * Any proactive template is marked potentially billable (Meta charges Utility/Marketing/Auth templates)
            and BLOCKED when WHATSAPP_PAID_MESSAGES_ALLOWED=false or monthly INR budget exceeded.
          * Free-form service messages require BOTH an active 24h inbound service window AND verified remaining
            free monthly service quota (< WHATSAPP_MONTHLY_FREE_SERVICE_QUOTA, default 1,000/month).
    """

    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.cfg = cfg
        self.storage = storage
        self._mem_dedup: Dict[str, float] = {}
        self._rate_window: Deque[float] = deque()

    def _allowed_recipients(self) -> List[str]:
        if hasattr(self.cfg, "allowed_whatsapp_recipients"):
            return self.cfg.allowed_whatsapp_recipients()
        out = []
        for item in str(getattr(self.cfg, "WHATSAPP_RECIPIENTS", "") or "").replace(";", ",").split(","):
            digits = "".join(ch for ch in item.strip() if ch.isdigit())
            if 10 <= len(digits) <= 15 and digits not in out:
                out.append(digits)
        return out

    def _credentials_configured(self) -> bool:
        token = str(getattr(self.cfg, "WHATSAPP_ACCESS_TOKEN", "") or "").strip()
        phone_id = str(getattr(self.cfg, "WHATSAPP_PHONE_NUMBER_ID", "") or "").strip()
        return bool(token and phone_id and self._allowed_recipients())

    def send_message(
        self,
        text: str,
        symbol: str = "",
        recipient: Optional[str] = None,
        template_name: Optional[str] = None,
        template_params: Optional[List[str]] = None,
        priority: str = "default",
        category: str = "GENERAL",
        dedup_key: str = "",
        allow_duplicate: bool = False,
    ) -> Dict[str, Any]:
        def _block(code: str, reason: str, ok_flag: bool = False) -> Dict[str, Any]:
            if self.storage:
                self.storage.log_alert(
                    "WHATSAPP", symbol, text, False, reason,
                    dedup_key=dedup_key, priority=priority, category=category, delivery_status=code,
                )
            return {
                "ok": ok_flag,
                "delivered": False,
                "blocked": True,
                "block_reason": code,
                "channel": "WHATSAPP",
                "delivery_status": code,
                "billable": False,
                "estimated_cost_inr": 0.0,
                "note": reason,
            }

        if not getattr(self.cfg, "WHATSAPP_ENABLED", False):
            return _block("WHATSAPP_DISABLED", "WhatsApp Cloud API disabled (WHATSAPP_ENABLED=false).", ok_flag=True)

        token = str(getattr(self.cfg, "WHATSAPP_ACCESS_TOKEN", "") or "").strip()
        phone_id = str(getattr(self.cfg, "WHATSAPP_PHONE_NUMBER_ID", "") or "").strip()
        allowed = self._allowed_recipients()
        if not token or not phone_id:
            return _block("MISSING_CREDENTIALS", "WhatsApp credentials incomplete (WHATSAPP_ACCESS_TOKEN/WHATSAPP_PHONE_NUMBER_ID required).")
        if not allowed:
            return _block("MISSING_RECIPIENTS", "No allowlisted E.164 WhatsApp recipients configured in WHATSAPP_RECIPIENTS.")

        target_raw = recipient or allowed[0]
        target = "".join(ch for ch in str(target_raw) if ch.isdigit())
        if not (10 <= len(target) <= 15) or target not in allowed:
            return _block("RECIPIENT_NOT_ALLOWLISTED", f"Recipient '{target_raw}' invalid or not in WHATSAPP_RECIPIENTS allowlist.")

        if self.storage:
            contact = self.storage.get_whatsapp_contact(target)
            if contact and (int(contact.get("opted_out") or 0) == 1 or int(contact.get("opted_in") or 1) == 0):
                return _block("RECIPIENT_OPTED_OUT", "Recipient opted out / withdrew WhatsApp notification consent.")
        else:
            contact = None

        dkey = _make_dedup_key("WHATSAPP", f"{symbol}:{target}", category, text, dedup_key)
        ttl = int(getattr(self.cfg, "ALERT_DEDUP_TTL_SECONDS", 900) or 900)
        if not allow_duplicate and ttl > 0:
            if time.time() < self._mem_dedup.get(dkey, 0.0) or (
                self.storage and self.storage.get_recent_dedup_alert("WHATSAPP", dkey, within_seconds=ttl)
            ):
                return {
                    "ok": True,
                    "delivered": False,
                    "blocked": True,
                    "deduplicated": True,
                    "block_reason": "DUPLICATE_ALERT",
                    "channel": "WHATSAPP",
                    "delivery_status": "DEDUPLICATED",
                    "note": "Duplicate WhatsApp alert suppressed inside dedup window.",
                }

        # Rate limiter (per-minute cap)
        now_ep = time.time()
        limit_pm = max(1, int(getattr(self.cfg, "WHATSAPP_RATE_LIMIT_PER_MINUTE", 10) or 10))
        while self._rate_window and (now_ep - self._rate_window[0]) > 60.0:
            self._rate_window.popleft()
        if len(self._rate_window) >= limit_pm:
            return _block("RATE_LIMITED", f"WhatsApp per-minute rate limit ({limit_pm}/min) reached.")

        # Strict Cost & Policy Protection Gate
        tpl_name = (template_name if template_name is not None else getattr(self.cfg, "WHATSAPP_TEMPLATE_NAME", "")).strip()
        paid_allowed = bool(getattr(self.cfg, "WHATSAPP_PAID_MESSAGES_ALLOWED", False))
        budget_inr = float(getattr(self.cfg, "WHATSAPP_MONTHLY_BUDGET_INR", 0.0) or 0.0)
        est_unit_cost = max(0.0, float(getattr(self.cfg, "WHATSAPP_ESTIMATED_MSG_COST_INR", 0.80) or 0.80))
        free_quota = int(getattr(self.cfg, "WHATSAPP_MONTHLY_FREE_SERVICE_QUOTA", 1000) or 1000)

        if not self.storage:
            return _block("USAGE_UNVERIFIABLE", "Cannot verify WhatsApp monthly usage without storage; blocking send to prevent unbudgeted cost.")

        usage = self.storage.get_monthly_whatsapp_usage()

        if tpl_name:
            # Meta charges utility/marketing/auth template messages per delivered message (even in 24h window)
            billable = True
            est_cost = est_unit_cost
            if not paid_allowed:
                return _block("PAID_MESSAGING_DISABLED", "Blocked billable WhatsApp template message: WHATSAPP_PAID_MESSAGES_ALLOWED=false.")
            if (usage["total_estimated_cost_inr"] + est_cost) > budget_inr:
                return _block(
                    "MONTHLY_BUDGET_EXCEEDED",
                    f"Blocked WhatsApp send: monthly spend ₹{usage['total_estimated_cost_inr']:.2f} + ₹{est_cost:.2f} exceeds budget ₹{budget_inr:.2f}.",
                )
            msg_payload: Dict[str, Any] = {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": target,
                "type": "template",
                "template": {
                    "name": tpl_name,
                    "language": {"code": getattr(self.cfg, "WHATSAPP_TEMPLATE_LANG", "en_IN") or "en_IN"},
                    "components": (
                        [{"type": "body", "parameters": [{"type": "text", "text": str(p)[:500]} for p in template_params]}]
                        if template_params
                        else [{"type": "body", "parameters": [{"type": "text", "text": text[:900]}]}]
                    ),
                },
            }
        else:
            # Free-form service message requires open 24h inbound window + verified free service quota remaining
            win_exp = float((contact or {}).get("window_expires_epoch") or 0.0)
            if win_exp <= now_ep:
                return _block(
                    "NO_ACTIVE_24H_WINDOW",
                    "Blocked free-form WhatsApp service reply: no open 24h user-initiated service window; proactive templates require paid authorization.",
                )
            if usage["free_service_sent"] >= free_quota:
                billable = True
                est_cost = est_unit_cost
                if not paid_allowed:
                    return _block("FREE_QUOTA_EXHAUSTED", f"Blocked WhatsApp message: free monthly service quota ({free_quota}) exhausted and paid messaging disabled.")
                if (usage["total_estimated_cost_inr"] + est_cost) > budget_inr:
                    return _block("MONTHLY_BUDGET_EXCEEDED", "Blocked WhatsApp message: monthly INR budget exceeded after free service quota.")
            else:
                billable = False
                est_cost = 0.0

            msg_payload = {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": target,
                "type": "text",
                "text": {"preview_url": False, "body": text[:4096]},
            }

        api_ver = (getattr(self.cfg, "WHATSAPP_API_VERSION", "v21.0") or "v21.0").strip().lstrip("/")
        url = f"https://graph.facebook.com/{api_ver}/{phone_id}/messages"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        max_ret = int(getattr(self.cfg, "ALERT_MAX_RETRIES", 2) or 0)

        try:
            resp = _post_with_retry(url, json_payload=msg_payload, headers=headers, timeout=8.0, max_retries=max_ret)
            ok = resp.status_code in (200, 201)
            msg_id = ""
            err_detail = ""
            try:
                body = resp.json() or {}
                if ok:
                    msgs = body.get("messages") or []
                    if msgs and isinstance(msgs[0], dict):
                        msg_id = str(msgs[0].get("id") or "")
                else:
                    err_obj = body.get("error") or {}
                    err_detail = str(err_obj.get("message") or "").strip()
            except Exception:
                err_detail = (resp.text or "").strip()[:120]

            if ok:
                self._rate_window.append(time.time())
                if ttl > 0:
                    self._mem_dedup[dkey] = time.time() + ttl
                note = f"Accepted by Meta WhatsApp Cloud API ({'billable' if billable else 'free-service-tier'})"
                d_stat = "SENT"
            else:
                note = f"Meta WhatsApp API HTTP {resp.status_code}" + (f": {err_detail}" if err_detail else "")
                d_stat = "FAILED"
                logger.warning(note)

            self.storage.log_alert(
                "WHATSAPP",
                symbol,
                text,
                ok,
                note,
                dedup_key=dkey,
                priority=priority,
                category=category,
                provider_msg_id=msg_id,
                delivery_status=d_stat,
                billable=billable if ok else False,
                estimated_cost_inr=est_cost if ok else 0.0,
            )
            return {
                "ok": ok,
                "delivered": ok,
                "blocked": False,
                "channel": "WHATSAPP",
                "message_id": msg_id,
                "delivery_status": d_stat,
                "billable": billable if ok else False,
                "estimated_cost_inr": est_cost if ok else 0.0,
                "note": note,
            }
        except Exception as exc:
            note = f"Meta WhatsApp API error: {type(exc).__name__}: {exc}"
            logger.warning(note)
            self.storage.log_alert(
                "WHATSAPP", symbol, text, False, note,
                dedup_key=dkey, priority=priority, category=category, delivery_status="FAILED",
            )
            return {"ok": False, "delivered": False, "blocked": False, "channel": "WHATSAPP", "delivery_status": "FAILED", "note": note}


def verify_whatsapp_webhook(mode: str, verify_token: str, challenge: str, expected_token: str) -> Optional[str]:
    """Verify Meta webhook subscription handshake safely using constant-time comparison."""
    exp = str(expected_token or "").strip()
    if mode == "subscribe" and exp and hmac.compare_digest(str(verify_token or ""), exp):
        return str(challenge or "")
    return None


def verify_whatsapp_signature(raw_body: bytes, signature_header: str, app_secret: str) -> bool:
    """Validate X-Hub-Signature-256 HMAC signature against WHATSAPP_APP_SECRET."""
    secret = str(app_secret or "").strip()
    sig = str(signature_header or "").strip()
    if not secret or not sig.startswith("sha256="):
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body or b"", hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}", sig)


def process_whatsapp_webhook(payload: Dict[str, Any], storage: AssistantStorage) -> Dict[str, Any]:
    """
    Process verified Meta Cloud webhook delivery statuses, billing metadata, and inbound opt-in/opt-out.
    Strictly never executes broker trades from inbound WhatsApp content.
    """
    statuses_updated = 0
    inbound_processed = 0
    opt_outs = 0
    now_ep = time.time()

    for entry in payload.get("entry") or []:
        for chg in entry.get("changes") or []:
            val = chg.get("value") or {}
            for st in val.get("statuses") or []:
                mid = str(st.get("id") or "").strip()
                stat = str(st.get("status") or "").upper()
                pricing = st.get("pricing") or {}
                billable_val = pricing.get("billable")
                errs = st.get("errors") or []
                err_note = None
                if errs and isinstance(errs[0], dict):
                    err_note = f"Meta webhook failed: {errs[0].get('title') or errs[0].get('message') or errs[0].get('code')}"
                elif stat:
                    err_note = f"Webhook status: {stat}"
                if mid and storage.update_alert_delivery_status(
                    provider_msg_id=mid,
                    delivery_status=stat or "UPDATED",
                    status_note=err_note,
                    billable=bool(billable_val) if billable_val is not None else None,
                ):
                    statuses_updated += 1

            for msg in val.get("messages") or []:
                sender = str(msg.get("from") or "").strip()
                if not sender:
                    continue
                ts_raw = msg.get("timestamp")
                try:
                    msg_ep = float(ts_raw) if ts_raw else now_ep
                except Exception:
                    msg_ep = now_ep
                body_txt = str((msg.get("text") or {}).get("body") or "").strip().upper()
                if body_txt in ("STOP", "UNSUBSCRIBE", "OPTOUT", "OPT OUT", "CANCEL"):
                    storage.upsert_whatsapp_contact(sender, opted_in=False, opted_out=True, last_inbound_epoch=msg_ep)
                    opt_outs += 1
                else:
                    storage.upsert_whatsapp_contact(sender, opted_in=True, opted_out=False, last_inbound_epoch=msg_ep)
                inbound_processed += 1

    return {
        "ok": True,
        "statuses_updated": statuses_updated,
        "inbound_processed": inbound_processed,
        "opt_outs": opt_outs,
        "trades_executed": 0,
    }


class AlertDispatcher:
    def __init__(self, cfg: AlertConfig, storage: Optional[AssistantStorage] = None):
        self.cfg = cfg
        self.storage = storage
        self.ntfy = NtfyPushAdapter(cfg, storage)
        self.telegram = TelegramAlertAdapter(cfg, storage)
        self.whatsapp = WhatsAppAlertAdapter(cfg, storage)
        self._bot_thread: Optional[threading.Thread] = None
        self._bot_running = False

    def channel_status(self) -> Dict[str, Any]:
        tg_ids = self.telegram._chat_ids()
        ntfy_enabled = bool(getattr(self.cfg, "NTFY_ENABLED", True))
        tg_enabled = bool(getattr(self.cfg, "TELEGRAM_ENABLED", True))
        wa_enabled = bool(getattr(self.cfg, "WHATSAPP_ENABLED", False))

        ntfy_cfg = ntfy_enabled and bool((self.cfg.NTFY_TOPIC or "").strip())
        tg_cfg = tg_enabled and bool((self.cfg.TELEGRAM_BOT_TOKEN or "").strip() and tg_ids)
        wa_cfg = wa_enabled and self.whatsapp._credentials_configured()

        logs = self.storage.get_alerts(limit=40) if self.storage else []
        ntfy_logs = [x for x in logs if x.get("channel") == "NTFY"]
        tg_logs = [x for x in logs if x.get("channel") == "TELEGRAM"]
        wa_logs = [x for x in logs if x.get("channel") == "WHATSAPP"]

        wa_usage = self.storage.get_monthly_whatsapp_usage() if self.storage else {
            "usage_month": "", "total_sent": 0, "free_service_sent": 0, "billable_sent": 0, "total_estimated_cost_inr": 0.0,
        }

        ntfy_state = _channel_state_from_logs(enabled=ntfy_enabled, configured=ntfy_cfg, recent_logs=ntfy_logs)
        tg_state = _channel_state_from_logs(enabled=tg_enabled, configured=tg_cfg, recent_logs=tg_logs)
        wa_state = _channel_state_from_logs(enabled=wa_enabled, configured=wa_cfg, recent_logs=wa_logs)

        raw_topic = (self.cfg.NTFY_TOPIC or "").strip().lstrip("/")
        masked_topic = None
        if raw_topic:
            masked_topic = f"{raw_topic[:3]}***{raw_topic[-2:]}" if len(raw_topic) > 6 else "***"
        ntfy_note = None
        if ntfy_state in ("FAILED", "RATE_LIMITED") and ntfy_logs:
            raw_note = str(ntfy_logs[0].get("status_note") or "").strip()
            ntfy_note = raw_note.replace(raw_topic, "<redacted>")[:120] if raw_topic else raw_note[:120]

        return {
            "ntfy_configured": ntfy_cfg,
            "ntfy_topic_masked": masked_topic,
            "ntfy_status": ntfy_state,
            "ntfy_last_note": ntfy_note,
            "telegram_configured": tg_cfg,
            "telegram_recipients": len(tg_ids),
            "telegram_status": tg_state,
            "whatsapp_configured": wa_cfg,
            "whatsapp_enabled": wa_enabled,
            "whatsapp_top3_only": bool(getattr(self.cfg, "WHATSAPP_TOP3_ONLY", True)),
            "whatsapp_status": wa_state,
            "whatsapp_paid_allowed": bool(getattr(self.cfg, "WHATSAPP_PAID_MESSAGES_ALLOWED", False)),
            "whatsapp_monthly_budget_inr": float(getattr(self.cfg, "WHATSAPP_MONTHLY_BUDGET_INR", 0.0) or 0.0),
            "whatsapp_usage": wa_usage,
        }

    def broadcast(
        self,
        text: str,
        symbol: str = "",
        channels: Optional[list[str]] = None,
        title: str = "DHANVIX BY CMS Signal",
        priority: str = "default",
        category: str = "GENERAL",
        dedup_key: str = "",
        allow_duplicate: bool = False,
    ) -> list[Dict[str, Any]]:
        cat_up = str(category or "GENERAL").strip().upper()
        wa_enabled = bool(getattr(self.cfg, "WHATSAPP_ENABLED", False))
        wa_top3_only = bool(getattr(self.cfg, "WHATSAPP_TOP3_ONLY", True))
        wa_cat_allowed = (not wa_top3_only) or (cat_up in WHATSAPP_TOP3_CATEGORIES)
        raw_targets = [c.upper() for c in (channels or (["NTFY", "TELEGRAM"] + (["WHATSAPP"] if (wa_enabled and wa_cat_allowed) else [])))]
        explicit_wa = "WHATSAPP" in raw_targets
        targets: List[str] = []
        for t in raw_targets:
            if t == "ALL":
                targets.extend(["NTFY", "TELEGRAM", "WHATSAPP"] if (wa_enabled and wa_cat_allowed) else ["NTFY", "TELEGRAM"])
            else:
                targets.append(t)
        seen: List[str] = []
        for t in targets:
            if t not in seen:
                seen.append(t)

        outcomes = []
        if "NTFY" in seen:
            outcomes.append(
                self.ntfy.send_message(
                    text, symbol=symbol, title=title, priority=priority,
                    category=category, dedup_key=dedup_key, allow_duplicate=allow_duplicate,
                )
            )
        if "TELEGRAM" in seen:
            outcomes.append(
                self.telegram.send_message(
                    text, symbol=symbol, priority=priority,
                    category=category, dedup_key=dedup_key, allow_duplicate=allow_duplicate,
                )
            )
        if "WHATSAPP" in seen:
            if not wa_cat_allowed:
                if explicit_wa:
                    outcomes.append({
                        "ok": True,
                        "delivered": False,
                        "blocked": True,
                        "block_reason": "WHATSAPP_TOP3_ONLY",
                        "channel": "WHATSAPP",
                        "delivery_status": "BLOCKED",
                        "note": "Blocked non-Top-3 alert on WhatsApp (WHATSAPP_TOP3_ONLY=true).",
                    })
            else:
                outcomes.append(
                    self.whatsapp.send_message(
                        text, symbol=symbol, priority=priority,
                        category=category, dedup_key=dedup_key, allow_duplicate=allow_duplicate,
                    )
                )
        return outcomes

    def start_telegram_bot(
        self,
        query_handler: Callable[[str], str],
        meta_handler: Optional[Callable[..., Dict[str, Any]]] = None,
    ):
        """Starts optional background long-polling listener when TELEGRAM_BOT_TOKEN is configured."""
        token = (self.cfg.TELEGRAM_BOT_TOKEN or "").strip()
        if not token or not getattr(self.cfg, "TELEGRAM_ENABLED", True) or self._bot_running:
            return
        self._bot_running = True

        def _poll_loop():
            offset = 0
            base_url = f"https://api.telegram.org/bot{token}"
            while self._bot_running:
                try:
                    allowed_chats = set(
                        self.cfg.allowed_telegram_chat_ids()
                        if hasattr(self.cfg, "allowed_telegram_chat_ids")
                        else self.telegram._chat_ids()
                    )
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
                        uid_raw = str(upd.get("update_id") or "")
                        if uid_raw.isdigit():
                            offset = max(offset, int(uid_raw) + 1)
                        msg = upd.get("message") or upd.get("edited_message") or {}
                        chat_obj = msg.get("chat") or {}
                        chat_id = str(chat_obj.get("id") or "")
                        sender_name = str(
                            (msg.get("from") or {}).get("username")
                            or (msg.get("from") or {}).get("first_name")
                            or ""
                        )
                        txt = (msg.get("text") or "").strip()
                        if not txt or not chat_id:
                            continue
                        if uid_raw and self.storage and hasattr(self.storage, "has_telegram_update_id"):
                            if self.storage.has_telegram_update_id(uid_raw):
                                continue
                        if not allowed_chats or chat_id not in allowed_chats:
                            if self.storage and hasattr(self.storage, "record_telegram_message"):
                                self.storage.record_telegram_message(
                                    update_id=uid_raw or None,
                                    chat_id=chat_id,
                                    sender_name=sender_name,
                                    direction="INBOUND",
                                    command="UNAUTHORIZED",
                                    raw_text=txt,
                                    response_text="",
                                    authorized=False,
                                    status="REJECTED_UNAUTHORIZED",
                                )
                            continue
                        try:
                            if meta_handler is not None:
                                res = meta_handler(
                                    text=txt,
                                    chat_id=chat_id,
                                    update_id=uid_raw or None,
                                    sender_name=sender_name,
                                )
                                reply = str((res or {}).get("reply") or "")
                            else:
                                reply = str(query_handler(txt) or "")
                        except Exception as q_exc:
                            reply = f"Error analyzing request: {q_exc}"
                        if reply:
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
