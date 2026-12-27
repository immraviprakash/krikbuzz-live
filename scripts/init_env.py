"""Create local development settings without echoing secrets. Never overwrite a file."""

from pathlib import Path
import secrets

root = Path(__file__).resolve().parents[1]
settings = (root / ".env.example").read_text(encoding="utf-8")
settings = settings.replace("CHANGE_ME", secrets.token_hex(24)).replace(
    "JWT_SECRET=", "JWT_SECRET=" + secrets.token_hex(48)
)
with (root / ".env").open("x", encoding="utf-8") as output:
    output.write(settings)
