"""Loopback-only test inbox. Excluded from the release and never served over HTTP."""

import asyncio
import hashlib
import os
from pathlib import Path
from urllib.parse import urlsplit


def check_local():
    if not (
        os.environ["APP_ENV"] == "development"
        and os.environ["TEST_SCHEMA"].startswith(("browser_", "review_"))
        and os.environ["MAIL_TRANSPORT"] == "disabled"
        and urlsplit(os.environ["DATABASE_URL"]).hostname
        in ("127.0.0.1", "localhost", "::1")
    ):
        raise RuntimeError("Local fixtures require an isolated loopback database")


def install(inbox: Path):
    check_local()
    from app import mail

    inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ["KRIKBUZZ_INBOX"] = str(inbox)

    async def capture(email, purpose, code):
        if not email.endswith(".test"):
            raise ValueError("Use synthetic .test addresses only")
        path = inbox / (hashlib.sha256(email.encode()).hexdigest() + ".eml")
        content = f"Subject: Krikbuzz {purpose} verification\n\n{code}\n"
        path.write_text(content, encoding="utf8")

        def expire():
            if path.exists() and path.read_text(encoding="utf8") == content:
                path.unlink()

        asyncio.get_running_loop().call_later(300, expire)

    mail.require_delivery = lambda: None
    mail.deliver = capture
