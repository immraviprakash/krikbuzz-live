"""Explicit free-tier model allowlist. All external budgets default to zero."""

import os

GRANITE = "@cf/ibm-granite/granite-4.0-h-micro"
CLEF = "@cf/cloudflare/clef-flash"
GEMINI = "gemini-3.1-flash-lite"
GROQ = "openai/gpt-oss-20b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


def number(name, default, low, high, cast=int):
    try:
        value = cast(os.getenv(name, str(default)))
    except ValueError:
        raise ValueError(f"Invalid {name}") from None
    if not low <= value <= high:
        raise ValueError(f"Invalid {name}")
    return value


def provider(kind):
    if kind == "match_summary":
        kind = "summary"
    value = os.getenv(f"AI_{kind.upper()}_PROVIDER", "off").strip().lower()
    if kind == "commentary" and value == "local":
        return value
    if value not in {"off", "cloudflare", "gemini", "groq"}:
        raise ValueError(f"Invalid provider for {kind}")
    return value


def configured(name):
    required = {
        "cloudflare": (
            "CLOUDFLARE_ACCOUNT_ID",
            "CLOUDFLARE_API_TOKEN",
        ),
        "gemini": ("GEMINI_API_KEY",),
        "groq": ("GROQ_API_KEY",),
    }
    return name in required and all(os.getenv(k, "").strip() for k in required[name])


def budgets(group):
    return tuple(
        number(group.upper() + suffix, 0, 0, 2_000_000_000)
        for suffix in ("_PER_HOUR", "_TOKENS_PER_HOUR")
    )


def model(name, kind):
    if name == "cloudflare":
        if kind == "moderation":
            return os.getenv("CLOUDFLARE_MODERATION_MODEL", CLEF)
        return os.getenv("CLOUDFLARE_MODEL", GRANITE)
    if name == "gemini":
        return os.getenv("GEMINI_MODEL", GEMINI)
    if name == "groq" and os.getenv("AI_ENDPOINT", GROQ_URL) == GROQ_URL:
        return os.getenv("AI_MODEL", "")
    return ""


def approved(name, kind, selected):
    expected = {
        "cloudflare": CLEF if kind == "moderation" else GRANITE,
        "gemini": GEMINI,
        "groq": GROQ,
    }
    return name in expected and selected == expected[name]


def group(kind):
    return kind if kind in ("ask", "moderation") else "background"


# Explicit opt-in. A positive checkpoint limits one acceptance to the next
# 50 sequences, including across process restarts. -1 allows ongoing new balls.
granite_window = number("GRANITE_AFTER_SEQ", 0, -1, 2**63 - 1)


def granite_eligible(seq):
    return granite_window == -1 or (
        granite_window > 0 and granite_window < seq <= granite_window + 50
    )


features = ("commentary", "summary", "match_summary", "ask", "moderation")
groups = ("background", "ask", "moderation")
concurrency = {k: number(k.upper() + "_CONCURRENCY", 2, 1, 16) for k in groups}
timeout = number("AI_TIMEOUT", 4, 0.1, 25, float)
free_only = number("AI_FREE_ONLY_CONFIRMED", 0, 0, 1) == 1
fallback = number("AI_PROVIDER_FALLBACK_ENABLED", 0, 0, 1) == 1
reserve_percent = max(20, number("AI_RESERVE_PERCENT", 20, 0, 99))
rehearsal_until = number("AI_REHEARSAL_UNTIL", 0, 0, 4_294_967_295)
viewers_only = number("AI_BACKGROUND_VIEWERS_ONLY", 0, 0, 1) == 1
attempts = number("AI_MAX_ATTEMPTS", 5, 1, 10)
enabled = number("AI_ENABLED", 0, 0, 1) == 1
for feature in features:
    provider(feature)
for pool in groups:
    budgets(pool)
# Validate before the simulator starts. Never discover malformed budgets inside a tick.
for name in ("CLOUDFLARE", "GROQ", "GEMINI"):
    for suffix in ("RPM", "RPD", "INPUT_TPM", "OUTPUT_TPM", "TPD"):
        number(name + "_" + suffix, 0, 0, 100_000_000)
    number(name + "_CONCURRENCY", 2, 1, 16)
number("CLOUDFLARE_NEURONS_PER_DAY", 0, 0, 10000)
ask_per_minute = number("ASK_PER_USER_PER_MINUTE", 12, 1, 12)
feature_hourly = {
    kind: number(kind.upper() + "_PER_HOUR", 2_000_000_000, 0, 2_000_000_000)
    for kind in ("commentary", "summary", "match_summary")
}
