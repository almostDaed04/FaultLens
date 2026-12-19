"""Optional HTTPS (Resend) and stdlib SMTP delivery for password reset links."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from urllib.parse import urlencode

import httpx

from .config import Settings

logger = logging.getLogger(__name__)
RESEND_ENDPOINT = "https://api.resend.com/emails"


def build_reset_url(frontend_url: str, token: str) -> str:
    base = (frontend_url or "http://127.0.0.1:3000").rstrip("/")
    return f"{base}/settings?{urlencode({'reset_token': token})}"


def _build_body(settings: Settings, token: str) -> tuple[str, str]:
    reset_url = build_reset_url(settings.frontend_url, token)
    minutes = max(1, settings.reset_token_ttl_s // 60)
    subject = "Reset your FaultLens password"
    text = (
        "A password reset was requested for your FaultLens account.\n\n"
        f"Open this link within {minutes} minutes to set a new password:\n"
        f"{reset_url}\n\n"
        "Or paste this reset token on Connections → Forgot password → Have a reset token?:\n"
        f"{token}\n\n"
        "If you did not request this, you can safely ignore this email."
    )
    return subject, text


def send_password_reset_email(settings: Settings, to_email: str, token: str) -> bool:
    """Send a password reset link via Resend HTTPS API (preferred) or SMTP fallback."""
    sender = settings.smtp_from or "onboarding@resend.dev"
    subject, text = _build_body(settings, token)

    # Prefer Resend HTTPS API (port 443 works on Render Free where SMTP ports are blocked).
    if settings.resend_api_key:
        try:
            resp = httpx.post(
                RESEND_ENDPOINT,
                timeout=10.0,
                headers={
                    "Authorization": f"Bearer {settings.resend_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": sender,
                    "to": [to_email],
                    "subject": subject,
                    "text": text,
                },
            )
            resp.raise_for_status()
            return True
        except Exception:
            logger.exception("Failed to deliver password reset email via Resend")
            return False

    if not settings.smtp_host or not settings.smtp_from:
        logger.warning(
            "Password reset requested, but no email provider is configured "
            "(set FAULTLENS_RESEND_API_KEY or FAULTLENS_SMTP_HOST + FAULTLENS_SMTP_FROM)."
        )
        return False

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.smtp_from
    message["To"] = to_email
    message.set_content(text)

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
            if settings.smtp_use_tls:
                smtp.starttls()
            if settings.smtp_user and settings.smtp_password:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(message)
        return True
    except Exception:
        logger.exception("Failed to deliver password reset email via SMTP")
        return False
