"""Gmail SMTP/IMAP adapter with DRY_RUN safety, RFC threading, and reply/bounce parsing."""

from __future__ import annotations

import email
import email.policy
import imaplib
import logging
import re
import smtplib
import socket
import ssl
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr, parsedate_to_datetime
from typing import Any

from app.adapters.base import IncomingEmail, MailerAdapter, OutgoingEmail, SendResult
from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


def _create_ipv4_preferred_connection(
    host: str, port: int, timeout: float = 20.0
) -> socket.socket:
    """Connect preferring IPv4 (AF_INET) to avoid Errno 101 Network is unreachable on IPv4-only cloud containers."""
    last_exc: OSError | None = None
    for family in (socket.AF_INET, socket.AF_UNSPEC):
        try:
            infos = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
        except OSError as exc:
            last_exc = exc
            continue
        for af, socktype, proto, _canon, sa in infos:
            sock: socket.socket | None = None
            try:
                sock = socket.socket(af, socktype, proto)
                sock.settimeout(timeout)
                sock.connect(sa)
                return sock
            except OSError as exc:
                last_exc = exc
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
    if last_exc is not None:
        raise last_exc
    return socket.create_connection((host, port), timeout=timeout)


class _IPv4SMTP(smtplib.SMTP):
    """SMTP client that prefers IPv4 sockets while preserving TLS SNI hostname verification."""

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return _create_ipv4_preferred_connection(host, port, timeout)


class _IPv4SMTP_SSL(smtplib.SMTP_SSL):
    """SMTP_SSL client that prefers IPv4 sockets while preserving TLS SNI hostname verification."""

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        raw_sock = _create_ipv4_preferred_connection(host, port, timeout)
        return self.context.wrap_socket(raw_sock, server_hostname=self._host)


class _IPv4IMAP4_SSL(imaplib.IMAP4_SSL):
    """IMAP4_SSL client that prefers IPv4 sockets while preserving TLS SNI hostname verification."""

    def _create_socket(self, timeout: float | None = None) -> socket.socket:
        raw_sock = _create_ipv4_preferred_connection(
            self.host, self.port, timeout or 20.0
        )
        return self.ssl_context.wrap_socket(raw_sock, server_hostname=self.host)

_BOUNCE_SENDER_RE = re.compile(
    r"(mailer-daemon|postmaster|mail delivery subsystem|delivery status)",
    re.IGNORECASE,
)
_BOUNCE_SUBJECT_RE = re.compile(
    r"(delivery status notification|undeliverable|mail delivery failed|"
    r"returned mail|failure notice|address not found|message not delivered)",
    re.IGNORECASE,
)


def classify_smtp_error(exc: BaseException) -> tuple[str, bool, str]:
    """Classify an SMTP/network exception into (category, retryable, concise_message)."""
    raw = f"{type(exc).__name__}: {exc}"
    low = raw.lower()
    # Gmail's own sending ceiling is NOT a bad recipient: the mailbox is exhausted for the day.
    if "5.4.5" in low or "sending limit" in low or "daily user sending" in low:
        return "mailbox_limit", False, f"Mailbox daily sending limit reached ({raw[:140]})"
    if isinstance(exc, smtplib.SMTPAuthenticationError) or "535" in low or "username and password not accepted" in low:
        return "auth_error", False, f"Authentication rejected ({raw[:160]})"
    if isinstance(exc, smtplib.SMTPRecipientsRefused) or any(code in low for code in ("550", "551", "553")):
        return "permanent_recipient", False, f"Recipient rejected ({raw[:160]})"
    if any(code in low for code in ("421", "450", "451", "452", "454", "quota", "too many")):
        return "rate_limited", True, f"Temporary SMTP throttling ({raw[:160]})"
    if isinstance(exc, (OSError, TimeoutError, socket.timeout, smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError)):
        return "transient_network", True, f"Network/connection error ({raw[:160]})"
    if isinstance(exc, smtplib.SMTPResponseException) and 400 <= exc.smtp_code < 500:
        return "transient_smtp", True, f"Temporary SMTP {exc.smtp_code} ({raw[:140]})"
    return "smtp_error", False, raw[:180]


def _extract_plain_body(msg: email.message.Message) -> str:
    """Extract clean text/plain body from a parsed MIME message."""
    if msg.is_multipart():
        parts: list[str] = []
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition") or "")
            if content_type in ("text/plain", "message/delivery-status") and "attachment" not in disposition.lower():
                try:
                    payload = part.get_payload(decode=True)
                    if payload is not None:
                        charset = part.get_content_charset() or "utf-8"
                        parts.append(payload.decode(charset, errors="replace"))
                    elif isinstance(part.get_payload(), str):
                        parts.append(part.get_payload())
                except Exception:
                    continue
        if parts:
            return "\n".join(parts).strip()
    else:
        try:
            payload = msg.get_payload(decode=True)
            if payload is not None:
                charset = msg.get_content_charset() or "utf-8"
                return payload.decode(charset, errors="replace").strip()
        except Exception:
            pass
        raw = msg.get_payload()
        if isinstance(raw, str):
            return raw.strip()
    return ""


def _parse_inbound_datetime(raw_date: str | None) -> datetime:
    if raw_date:
        try:
            dt = parsedate_to_datetime(raw_date)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def parse_raw_inbound_email(raw_bytes: bytes) -> IncomingEmail:
    """Parse raw RFC822 bytes into a normalized IncomingEmail."""
    msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    from_raw = str(msg.get("From") or "")
    from_name, from_addr = parseaddr(from_raw)
    subject = str(msg.get("Subject") or "").strip()
    rfc_id = str(msg.get("Message-ID") or "").strip() or None
    in_reply_to = str(msg.get("In-Reply-To") or "").strip() or None
    references = str(msg.get("References") or "").strip() or None
    received_at = _parse_inbound_datetime(str(msg.get("Date") or ""))
    body = _extract_plain_body(msg)

    is_bounce = bool(
        _BOUNCE_SENDER_RE.search(f"{from_name} {from_addr}")
        or _BOUNCE_SUBJECT_RE.search(subject)
        or msg.get_content_type() == "multipart/report"
    )
    return IncomingEmail(
        rfc_message_id=rfc_id,
        from_email=(from_addr or from_raw).strip().lower(),
        subject=subject,
        body=body,
        in_reply_to=in_reply_to,
        references=references,
        received_at=received_at,
        is_bounce=is_bounce,
    )


class GmailSMTPAdapter(MailerAdapter):
    """SMTP/IMAP mailer supporting Gmail App Passwords & custom domain SMTP later."""

    name = "gmail_smtp"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        username: str | None = None,
        password: str | None = None,
        smtp_host: str | None = None,
        smtp_port: int | None = None,
        imap_host: str | None = None,
        imap_port: int | None = None,
        sender_name: str | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self.smtp_host = smtp_host or cfg.smtp_host
        self.smtp_port = smtp_port or cfg.smtp_port
        self.imap_host = imap_host or cfg.imap_host
        self.imap_port = imap_port or cfg.imap_port
        self.username = username if username is not None else cfg.sender_email
        self.password = password if password is not None else cfg.smtp_password
        self.sender_name = sender_name or cfg.sender_name

    @property
    def is_configured(self) -> bool:
        return bool(self.username.strip() and self.password.strip())

    def _build_message(self, payload: OutgoingEmail) -> tuple[EmailMessage, str]:
        domain = payload.from_email.split("@", 1)[1] if "@" in payload.from_email else "localhost"
        rfc_id = payload.rfc_message_id or make_msgid(domain=domain)

        msg = EmailMessage()
        msg["From"] = formataddr((payload.from_name, payload.from_email))
        msg["To"] = payload.to_email
        msg["Subject"] = payload.subject
        msg["Message-ID"] = rfc_id
        if payload.in_reply_to:
            msg["In-Reply-To"] = payload.in_reply_to
        if payload.references:
            msg["References"] = payload.references
        elif payload.in_reply_to:
            msg["References"] = payload.in_reply_to
        # Plain text primary part + optional minimal Gmail-style HTML part for open tracking
        msg.set_content(payload.body, subtype="plain", charset="utf-8")
        if payload.html_body:
            msg.add_alternative(payload.html_body, subtype="html", charset="utf-8")
        return msg, rfc_id

    def send(
        self,
        email_payload: OutgoingEmail,
        *,
        dry_run: bool = True,
        socket_timeout: float = 8.0,
        max_attempts: int = 3,
        backoff_base_seconds: float = 1.0,
    ) -> SendResult:
        msg, rfc_id = self._build_message(email_payload)
        thread_ref = email_payload.references or email_payload.in_reply_to or rfc_id

        if dry_run:
            logger.info(
                "[DRY_RUN] Would send to=%s subject=%r rfc_id=%s",
                email_payload.to_email,
                email_payload.subject,
                rfc_id,
            )
            return SendResult(
                success=True,
                rfc_message_id=rfc_id,
                thread_ref=thread_ref,
                dry_run=True,
            )

        if not self.is_configured:
            return SendResult(
                success=False,
                rfc_message_id=rfc_id,
                thread_ref=thread_ref,
                error="config_error: SMTP credentials not configured. Set SMTP_PASSWORD in .env.",
                dry_run=False,
            )

        context = ssl.create_default_context()
        attempts = max(1, min(int(max_attempts), 3))
        last_err = ""

        for attempt in range(1, attempts + 1):
            try:
                if self.smtp_port == 465:
                    try:
                        with _IPv4SMTP_SSL(
                            self.smtp_host,
                            self.smtp_port,
                            timeout=socket_timeout,
                            context=context,
                        ) as server:
                            server.login(self.username, self.password)
                            server.send_message(msg)
                    except OSError as exc_465:
                        # Automatic STARTTLS port 587 fallback if host blocks port 465
                        logger.warning(
                            "SMTP port 465 failed on attempt %s/%s (%s); retrying STARTTLS on 587",
                            attempt,
                            attempts,
                            exc_465,
                        )
                        with _IPv4SMTP(self.smtp_host, 587, timeout=socket_timeout) as server:
                            server.starttls(context=context)
                            server.login(self.username, self.password)
                            server.send_message(msg)
                else:
                    with _IPv4SMTP(self.smtp_host, self.smtp_port, timeout=socket_timeout) as server:
                        server.starttls(context=context)
                        server.login(self.username, self.password)
                        server.send_message(msg)

                return SendResult(
                    success=True,
                    rfc_message_id=rfc_id,
                    thread_ref=thread_ref,
                    dry_run=False,
                )
            except Exception as exc:
                category, retryable, concise = classify_smtp_error(exc)
                last_err = f"{category}: {concise} (attempt {attempt}/{attempts})"
                if retryable and attempt < attempts:
                    sleep_s = max(0.0, backoff_base_seconds * (2 ** (attempt - 1)))
                    logger.warning(
                        "Transient SMTP failure for %s (%s); backing off %.1fs",
                        email_payload.to_email,
                        last_err,
                        sleep_s,
                    )
                    if sleep_s > 0:
                        time.sleep(sleep_s)
                    continue
                logger.exception("SMTP send failed for %s: %s", email_payload.to_email, last_err)
                break

        return SendResult(
            success=False,
            rfc_message_id=rfc_id,
            thread_ref=thread_ref,
            error=last_err,
            dry_run=False,
        )

    def test_connection(self) -> dict[str, Any]:
        """Verify SMTP & IMAP authentication without sending any email."""
        if not self.is_configured:
            return {
                "ok": False,
                "smtp_ok": False,
                "imap_ok": False,
                "error": "SMTP_PASSWORD is empty in .env",
            }
        smtp_ok = False
        imap_ok = False
        errors: list[str] = []

        context = ssl.create_default_context()
        try:
            if self.smtp_port == 465:
                try:
                    with _IPv4SMTP_SSL(
                        self.smtp_host, self.smtp_port, timeout=15, context=context
                    ) as server:
                        server.login(self.username, self.password)
                except OSError:
                    with _IPv4SMTP(self.smtp_host, 587, timeout=15) as server:
                        server.starttls(context=context)
                        server.login(self.username, self.password)
            else:
                with _IPv4SMTP(self.smtp_host, self.smtp_port, timeout=15) as server:
                    server.starttls(context=context)
                    server.login(self.username, self.password)
            smtp_ok = True
        except Exception as exc:
            errors.append(f"SMTP: {type(exc).__name__}: {exc}")

        try:
            with _IPv4IMAP4_SSL(self.imap_host, self.imap_port, ssl_context=context) as imap:
                imap.login(self.username, self.password)
                imap.logout()
            imap_ok = True
        except Exception as exc:
            errors.append(f"IMAP: {type(exc).__name__}: {exc}")

        return {
            "ok": smtp_ok and imap_ok,
            "smtp_ok": smtp_ok,
            "imap_ok": imap_ok,
            "error": "; ".join(errors) if errors else None,
        }

    def fetch_recent_inbound(
        self, *, since: datetime | None = None, limit: int = 50
    ) -> list[IncomingEmail]:
        """Fetch recent inbox emails via IMAP for reply and bounce detection."""
        if not self.is_configured:
            return []

        context = ssl.create_default_context()
        results: list[IncomingEmail] = []
        try:
            with _IPv4IMAP4_SSL(self.imap_host, self.imap_port, ssl_context=context) as imap:
                imap.login(self.username, self.password)
                imap.select("INBOX", readonly=True)

                if since is not None:
                    date_str = since.astimezone(timezone.utc).strftime("%d-%b-%Y")
                    status, data = imap.search(None, f'(SINCE "{date_str}")')
                else:
                    status, data = imap.search(None, "ALL")

                if status != "OK" or not data or not data[0]:
                    return []

                uids = data[0].split()[-limit:]
                for uid in reversed(uids):
                    f_status, msg_data = imap.fetch(uid, "(RFC822)")
                    if f_status != "OK" or not msg_data:
                        continue
                    for part in msg_data:
                        if isinstance(part, tuple) and isinstance(part[1], bytes):
                            parsed = parse_raw_inbound_email(part[1])
                            # Skip messages sent by ourselves
                            if parsed.from_email == self.username.strip().lower():
                                continue
                            results.append(parsed)
                            break
        except Exception as exc:
            logger.exception("IMAP poll failed: %s", exc)
        return results
