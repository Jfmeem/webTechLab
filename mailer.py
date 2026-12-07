import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException


def send_email(recipient, subject, body):
    mode = os.getenv("MAIL_MODE", "smtp")
    sender = os.getenv("SMTP_FROM")
    message = EmailMessage()
    message["From"] = sender or "skillswap@localhost"
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)

    try:
        if mode == "outbox":
            outbox = Path(__file__).resolve().parent / "mail_outbox"
            outbox.mkdir(exist_ok=True)
            with (outbox / f"{uuid4().hex}.eml").open("xb") as file:
                file.write(message.as_bytes())
        elif mode == "smtp" and sender and os.getenv("SMTP_HOST"):
            with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=10) as client:
                client.starttls(context=ssl.create_default_context())
                if os.getenv("SMTP_USERNAME"):
                    client.login(os.environ["SMTP_USERNAME"], os.getenv("SMTP_PASSWORD", ""))
                client.send_message(message)
        else:
            raise HTTPException(status_code=503, detail="Email delivery is not configured")
    except (OSError, ValueError, smtplib.SMTPException):
        raise HTTPException(status_code=503, detail="Could not deliver email. Try again shortly.") from None
