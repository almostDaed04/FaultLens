"""Optional stdlib SMTP delivery for password reset links."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from urllib.parse import urlencode

from .config import Settings

logger = logging.getLogger(__name__)


def build_reset_url(frontend_url: str, token: str) -> str:
    base = (frontend_url or "http://127.0.0.1:3000").rstrip("/")
    return f"{base}/settings?{urlencode({'reset_token': token})}"


def send_password_reset_email(settings: Settings, to_email: str, token: str) -> bool:
    """Send a password reset link via SMTP if configured; return True when dispatched."""
    if not settings.smtp_host or not settings.smtp_from:
        logger.warning(
            "Password reset requested for account, but SMTP is not configured (set FAULTLENS_SMTP_HOST and FAULTLENS_SMTP_FROM)."
        )
        return False

    reset_url = build_reset_url(settings.frontend_url, token)
    minutes = max(1, settings.reset_token_ttl_s // 60)
    message = EmailMessage()
    message["Subject"] = "Reset your FaultLens password"
    message["From"] = settings.smtp_from
    message["To"] = to_email
    message.set_content(
        "A password reset was requested for your FaultLens account.\n\n"
        f"Open this link within {minutes} minutes to set a new password:\n"
        f"{reset_url}\n\n"
        "Or paste this reset token on the Connections → Reset password tab:\n"
        f"{token}\n\n"
        "If you did not request this, you can safely ignore this email."
    )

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

