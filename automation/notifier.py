"""Système d'alertes multi-canaux (SQLite, Toast Windows, Webhook/Telegram, SMTP)."""

from email.message import EmailMessage
import json
import os
from pathlib import Path
import smtplib
import subprocess
from typing import Any, Optional

import requests

from config import NOTIFICATIONS_CONFIG
from database import save_notification


def load_notifications_config(config_path: Optional[str] = None) -> dict[str, Any]:
    """Charge la configuration des notifications."""
    path = Path(config_path or NOTIFICATIONS_CONFIG)
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def save_notifications_config(cfg: dict[str, Any], config_path: Optional[str] = None) -> None:
    """Sauvegarde la configuration des notifications."""
    path = Path(config_path or NOTIFICATIONS_CONFIG)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(cfg, handle, ensure_ascii=False, indent=2)


def _send_windows_toast(title: str, message: str) -> None:
    safe_title = title.replace("'", " ")[:80]
    safe_msg = message.replace("'", " ")[:200]
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        f"$n.ShowBalloonTip(5000, '{safe_title}', '{safe_msg}', [System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Milliseconds 300; $n.Dispose()"
    )
    subprocess.Popen(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def send_alert(
    title: str,
    message: str,
    level: str = "info",
    channel_override: Optional[str] = None,
    config: Optional[dict[str, Any]] = None,
    db_path: Optional[str] = None,
) -> dict[str, Any]:
    """Enregistre l'alerte dans SQLite et la diffuse sur les canaux activés."""
    cfg = config if config is not None else load_notifications_config()
    delivered: list[str] = ["sqlite"]
    errors: list[str] = []

    save_notification(
        title=title,
        message=message,
        level=level,
        channel=channel_override or "system",
        db_path=db_path,
    )

    if cfg.get("windows_toast"):
        try:
            _send_windows_toast(title, message)
            delivered.append("windows_toast")
        except Exception as exc:
            errors.append(f"windows_toast: {exc}")

    if cfg.get("webhook_enabled") and cfg.get("webhook_url"):
        try:
            resp = requests.post(
                cfg["webhook_url"],
                json={"title": title, "message": message, "level": level, "text": f"[{level.upper()}] {title}\n{message}"},
                timeout=10,
            )
            resp.raise_for_status()
            delivered.append("webhook")
        except Exception as exc:
            errors.append(f"webhook: {exc}")

    if cfg.get("telegram_enabled") and cfg.get("telegram_bot_token") and cfg.get("telegram_chat_id"):
        try:
            tg_url = f"https://api.telegram.org/bot{cfg['telegram_bot_token']}/sendMessage"
            resp = requests.post(
                tg_url,
                json={"chat_id": cfg["telegram_chat_id"], "text": f"[{level.upper()}] {title}\n{message}"},
                timeout=10,
            )
            resp.raise_for_status()
            delivered.append("telegram")
        except Exception as exc:
            errors.append(f"telegram: {exc}")

    if cfg.get("email_enabled") and cfg.get("smtp_host") and cfg.get("smtp_user") and cfg.get("email_to"):
        password_env = cfg.get("smtp_password_env", "MULTIAGENT_SMTP_PASSWORD")
        smtp_password = os.environ.get(password_env, "")
        if not smtp_password:
            errors.append(f"email: variable d'environnement {password_env} vide")
        else:
            try:
                msg = EmailMessage()
                msg["Subject"] = f"[MultiAgentAI - {level.upper()}] {title}"
                msg["From"] = cfg["smtp_user"]
                msg["To"] = cfg["email_to"]
                msg.set_content(message)
                with smtplib.SMTP(cfg["smtp_host"], int(cfg.get("smtp_port", 587)), timeout=15) as server:
                    server.starttls()
                    server.login(cfg["smtp_user"], smtp_password)
                    server.send_message(msg)
                delivered.append("email")
            except Exception as exc:
                errors.append(f"email: {exc}")

    return {"delivered": delivered, "errors": errors}
