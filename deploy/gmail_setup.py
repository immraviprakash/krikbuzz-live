"""Run over a pinned SSH terminal via gmail.ps1. Stage only, never activate."""

import getpass
import os
import re
import resource
import stat
import sys
import tempfile
import warnings
from pathlib import Path


def stage(directory):
    if os.geteuid() != 0 or not sys.stdin.isatty():
        sys.exit("A root SSH terminal is required.")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    warnings.simplefilter("error", getpass.GetPassWarning)
    config = directory / "production.env"
    destination = directory / "mail.env"
    for path, expected in (
        (directory, stat.S_IFDIR | 0o700),
        (config, stat.S_IFREG | 0o600),
    ):
        info = path.lstat()
        if info.st_uid != 0 or info.st_mode != expected:
            sys.exit("Check protected Krikbuzz configuration permissions.")
    if os.path.lexists(destination) or re.search(
        rb"(?m)^\s*(?:export\s+)?KRIK_MAIL_FILE\s*=", config.read_bytes()
    ):
        sys.exit("Mail configuration already present. No changes made.")
    address = input("Dedicated Gmail address: ").strip().lower()
    if (
        not re.fullmatch(r"[a-z0-9]+(?:\.[a-z0-9]+)*@gmail\.com", address)
        or len(address) > 74
    ):
        sys.exit("Expected a dedicated @gmail.com address.")
    password = getpass.getpass("Gmail app password (hidden): ").replace(" ", "")
    if not re.fullmatch(r"[a-zA-Z0-9]{16}", password):
        sys.exit("Expected a 16-character app password. No changes made.")
    # Atomic, create-only publication. The active environment is never edited.
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as temp:
        try:
            temp.write(
                "MAIL_TRANSPORT=gmail\nSMTP_HOST=smtp.gmail.com\nSMTP_PORT=587\n"
                "SMTP_STARTTLS=true\n"
                f"SMTP_USERNAME={address}\nSMTP_PASSWORD={password}\nMAIL_FROM={address}\n"
                "MAIL_FROM_NAME=Krikbuzz Live\nMAIL_DAILY_LIMIT=150\n"
            )
            temp.flush()
            os.fsync(temp.fileno())
            os.link(temp.name, destination)
        finally:
            os.unlink(temp.name)
    print("Protected mail.env staged. No mail sent. Public authentication unchanged.")


if __name__ == "__main__":
    try:
        stage(Path("/etc/krikbuzz"))
    except (Exception, KeyboardInterrupt):
        sys.exit(
            "Mail setup interrupted or unavailable. Check the protected configuration."
        )
