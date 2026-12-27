"""Model-written cricket calls, with facts bound to one committed delivery."""

import re

from app.domain.facts import delivery

PROMPT = (
    "State only this cricket outcome in one short sentence. Keep both letters: "
    "X bats, Y bowls. Example for two: X takes two off Y. "
    "For bowled: Y bowls X. No shot details, scores or labels."
)
# Existing "done" rows are single accepted calls. All other outcomes use the
# verified fallback unless they explicitly record a successful batch or reuse.
PROVENANCE = {"done": "AI_FRESH", "batched": "AI_BATCHED", "cached": "AI_CACHED"}


def provenance(status):
    return PROVENANCE.get(status, "DETERMINISTIC")


def display_status(status):
    if status == "cached":
        return "cached"
    return "ai" if status in ("done", "batched") else "deterministic"


BATCH_KEYS = "ABCDEF"
BATCH_PROMPT = (
    "One call per line. Keep the key and both letters X (batter), Y (bowler). "
    "Example for A two runs: A X takes two off Y. Only the outcome."
)

# These are post-generation constraints, never sent as choices to the model.
# Check whole clauses: a bag of allowed words cannot distinguish who bowled whom.
_RUNS = {
    "one run": r"(?:a single|one(?: run)?|1 run|a run)",
    "two runs": r"(?:a couple(?: of runs)?|two(?: runs)?|2 runs)",
    "three runs": r"(?:three(?: runs)?|3 runs)",
    "four": r"(?:a four|four(?: runs)?|4 runs|a boundary)",
    "six": r"(?:a six|six(?: runs)?|6 runs)",
}
_PATTERNS = {
    "dot ball": (
        r"Y (?:bowls|delivers|sends down) a dot(?: ball)? to X|"
        r"X (?:faces|plays) a dot(?: ball)? (?:from|off) Y|"
        r"X (?:scores no runs?|gets no runs?|cannot score|fails to score|scores zero runs) off Y|"
        r"(?:no runs?|a dot ball) for X (?:off|against) Y"
    ),
    "bowled": r"Y (?:bowls X(?: out)?|dismisses X)|X (?:is |gets )?bowled by Y",
    "four off a no-ball": (
        r"X (?:hits|scores|gets) (?:a four|four(?: runs)?) off (?:a )?no[- ]ball from Y|"
        r"four for X off (?:a )?no[- ]ball from Y"
    ),
}
for result, runs in _RUNS.items():
    verb = (
        "hits|scores|gets"
        if result in ("four", "six")
        else "scores|takes|gets|picks up|collects"
    )
    _PATTERNS[result] = (
        rf"X (?:{verb}) {runs} (?:off|against|from) Y|"
        rf"{runs} for X off Y|Y concedes {runs} to X"
    )
    if result in ("four", "six"):
        _PATTERNS[result] += rf"|X hits Y for (?:a )?{result}"
for result in ("wide", "no-ball"):
    extra = "wide" if result == "wide" else "no[- ]ball"
    _PATTERNS[result] = (
        rf"Y (?:bowls|delivers|sends down) a {extra} to X|"
        rf"(?:a )?{extra} from Y to X|X faces a {extra} from Y"
    )
_GRAMMAR = {k: re.compile(v, re.I | re.ASCII) for k, v in _PATTERNS.items()}


def payload(event):
    return {"seq": event["seq"], "outcome": delivery(event).rsplit(": ", 1)[1]}


def batch_payload(events):
    # Keys are scoped to one immutable, ordered claim. No model-supplied
    # name, sequence number or array position can select a delivery.
    if not 2 <= len(events) <= len(BATCH_KEYS):
        raise ValueError("Invalid commentary batch size")
    return {
        "items": {
            BATCH_KEYS[i]: payload(event)["outcome"] for i, event in enumerate(events)
        }
    }


def wire_input(data):
    """Keep sequence IDs on the claim. Send only known facts and local keys."""
    if "items" not in data:
        outcome = data["outcome"]
        if outcome not in _GRAMMAR:
            raise ValueError("Unknown delivery outcome")
        return outcome
    items = data["items"]
    if (
        "outcome" in data
        or not 2 <= len(items) <= len(BATCH_KEYS)
        or tuple(items) != tuple(BATCH_KEYS[: len(items)])
        or any(outcome not in _GRAMMAR for outcome in items.values())
    ):
        raise ValueError("Invalid commentary items")
    return "\n".join(f"{key} {outcome}" for key, outcome in items.items())


def parse_batch(text, items):
    if not isinstance(text, str) or len(text) > 1024:
        return {}
    seen, accepted = set(), {}
    for raw in text.splitlines():
        key, _, sentence = raw.strip().partition(" ")
        key = key.removesuffix(":")
        if key not in items:
            continue
        if key in seen:
            # Even two valid lines leave an ambiguous attribution.
            accepted.pop(key, None)
            continue
        seen.add(key)
        if valid(sentence, items[key]):
            accepted[key] = sentence
    return accepted


def sentence(text, limit):
    """Only unwrap one quoted line. Never extract a substring from a longer reply."""
    if not isinstance(text, str) or len(text) > limit:
        return ""
    text = text.strip()
    if len(text) >= 2 and (text[0], text[-1]) in {('"', '"'), ("'", "'"), ("“", "”")}:
        text = text[1:-1].strip()
    if not text.isprintable():
        return ""
    return re.sub(" +", " ", text)


def _clause(text):
    line = sentence(text, 90)
    # The two roles are fixed. Do not strip an incorrect role or a real name.
    line = re.sub(
        r"\b(?:batter X|bowler Y)\b", lambda m: m[0][-1], line, flags=re.I | re.ASCII
    )
    if line.endswith((".", "!")):
        line = line[:-1]
    # A whole digit can stand for the run word, but never replace a wrong
    # value with the expected one. The entire clause must still match.
    words = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "6": "six"}
    return re.sub(r"\b[012346]\b", lambda m: words[m[0]], line)


def rejection(text, outcome):
    clause = _clause(text)
    if not clause or clause.startswith(("{", "[", "<", "\x60")):
        return "format"
    if outcome not in _GRAMMAR:
        return "unknown_outcome"
    if _GRAMMAR[outcome].fullmatch(clause):
        return None
    if any(pattern.fullmatch(clause) for pattern in _GRAMMAR.values()):
        return "different_outcome"
    if re.search(r"\d", clause):
        return "unsupported_number"
    if sorted(re.findall(r"\b[XY]\b", clause.upper())) != ["X", "Y"]:
        return "player_slots"
    return "unsupported_clause"


def valid(text, outcome):
    return rejection(text, outcome) is None


def bind(event, text, candidates):
    if not valid(text, payload(event)["outcome"]):
        return None
    names = {"X": event["striker"], "Y": event["bowler"]}
    line = re.sub(r"\b[XYxy]\b", lambda m: names[m[0].upper()], _clause(text))
    # Only the existing, immutable factual suffix can add a milestone or result.
    prefix = delivery(event) + "."
    suffix = next((s[len(prefix) :] for s in candidates if s.startswith(prefix)), "")
    return line + "." + suffix
