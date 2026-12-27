"""Explicit SMTP transports. No provider discovery, fallback or automatic resend."""

import asyncio
import os
import re
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor
from email.headerregistry import Address
from email.message import EmailMessage

from email_validator import validate_email
from fastapi import HTTPException

GMAIL = "smtp.gmail.com"
SOCKET_TIMEOUT = 8
DELIVERY_TIMEOUT = 30
WORKERS = 3
slots = asyncio.Semaphore(WORKERS)
pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="smtp")


def require_delivery():
    env = os.environ
    transport = env.get("MAIL_TRANSPORT")
    try:
        sender = validate_email(
            env["MAIL_FROM"],
            test_environment=True,
            check_deliverability=False,
            allow_smtputf8=False,
        ).normalized
        name = env.get("MAIL_FROM_NAME", "Krikbuzz Live")
        if not name.strip() or not name.isprintable() or len(name) > 80:
            raise ValueError
        if transport == "gmail":
            # Only send the app password to Google's expected TLS endpoint.
            if (
                env.get("SMTP_HOST", GMAIL) != GMAIL
                or env.get("SMTP_PORT", "587") != "587"
                or env.get("SMTP_STARTTLS", "true").lower() != "true"
                or env["SMTP_USERNAME"].casefold() != sender.casefold()
                or not re.fullmatch(
                    r"[a-zA-Z0-9]{16}", env["SMTP_PASSWORD"].replace(" ", "")
                )
            ):
                raise ValueError
        elif transport == "ses":
            if not env["SES_SMTP_USER"].strip() or not env["SES_SMTP_PASSWORD"].strip():
                raise ValueError
        else:
            raise ValueError
    except (KeyError, ValueError):
        raise HTTPException(
            503, "Email verification is unavailable. Please try again later."
        ) from None


def _message(recipient: str, purpose: str, code: str) -> EmailMessage:
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("Invalid verification code format")
    title, action = {
        "signup": ("Verify your email", "finish creating your Krikbuzz account"),
        "reset": ("Password recovery", "reset your Krikbuzz password"),
    }[purpose]
    instruction = f"Enter this code in the window where you requested it to {action}."
    expiry = "Your code expires in five minutes."
    warning = "Never share this code with anyone, including Krikbuzz staff."
    notice = "If you did not request this code, you can safely ignore this email."
    message = EmailMessage()
    message["From"] = Address(
        os.getenv("MAIL_FROM_NAME", "Krikbuzz Live"), addr_spec=os.environ["MAIL_FROM"]
    )
    message["To"] = Address(addr_spec=recipient)
    message["Subject"] = f"Krikbuzz Live – Code to {action}"
    message.set_content(
        f"Krikbuzz Live | {title}\n\n{instruction}\n\n{code}\n\n{expiry}\n{warning}\n\n{notice}\n"
    )
    message.add_alternative(
        f"""<!doctype html>
<html lang="en"><body style="margin:0;background:#f1f4f8;color:#081830;font:16px/1.5 Arial,sans-serif">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0"><tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:480px;background:white">
<tr><td style="background:#081830;color:white;padding:20px 24px;font-size:21px;font-weight:bold;border-bottom:4px solid #ff701d">
Krikbuzz <span style="color:#ff924f">Live</span></td></tr>
<tr><td style="padding:24px">
<h1 style="font-size:23px;margin:0">{title}</h1>
<p>{instruction}</p>
<div style="background:#fff1e6;color:#081830;text-align:center;font:bold 32px/2 monospace;letter-spacing:5px">{code}</div>
<p>{expiry}</p><strong>{warning}</strong>
<p style="font-size:14px;color:#42516a;margin-bottom:0">{notice}</p>
</td></tr></table></td></tr></table></body></html>""",
        subtype="html",
    )
    return message


def _send(recipient: str, purpose: str, code: str):
    require_delivery()
    message = _message(recipient, purpose, code)
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if os.environ["MAIL_TRANSPORT"] == "gmail":
        with smtplib.SMTP(GMAIL, 587, timeout=SOCKET_TIMEOUT) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)  # Raises if STARTTLS is unavailable.
            smtp.ehlo()
            smtp.login(
                os.environ["SMTP_USERNAME"],
                os.environ["SMTP_PASSWORD"].replace(" ", ""),
            )
            smtp.send_message(message)
    else:
        with smtplib.SMTP_SSL(
            "email-smtp.ap-south-1.amazonaws.com",
            465,
            timeout=SOCKET_TIMEOUT,
            context=context,
        ) as smtp:
            smtp.login(os.environ["SES_SMTP_USER"], os.environ["SES_SMTP_PASSWORD"])
            smtp.send_message(message)


def _finished(job):
    # Keep a slot until the thread actually exits, even after cancellation or timeout.
    slots.release()
    if not job.cancelled():
        job.exception()  # Consume late failures without logging SMTP replies.


async def deliver(recipient, purpose, code):
    await asyncio.wait_for(slots.acquire(), timeout=2)
    try:
        job = asyncio.get_running_loop().run_in_executor(
            pool, _send, recipient, purpose, code
        )
    except BaseException:
        slots.release()
        raise
    job.add_done_callback(_finished)
    await asyncio.wait_for(asyncio.shield(job), timeout=DELIVERY_TIMEOUT)
