"""A ball-only vocabulary for constrained token decoding. No completed calls."""

import json
import re
from dataclasses import dataclass

from app.domain.facts import delivery
from app.domain.intelligence import match_call


@dataclass(frozen=True)
class Play:
    subject: str
    verbs: str
    adjectives: str
    nouns: str
    beneficiary: str
    plural: bool = False


BAT = "batter|striker"
BOWL = "bowler"
ATTACK = "batting side|batting team"
FIELD = "fielding side|fielding team"
GAIN = "takes|collects|picks up|gets|adds"
VALUE = "useful|handy|welcome|valuable|precious"
HIT = "fine|brilliant|superb|splendid|beautiful|lovely|terrific"
BOWLS = "delivers|sends down"

PLAYS = {
    "dot": Play(
        BOWL, BOWLS, "tidy|useful|valuable|welcome|fine", "dot ball|dot", FIELD
    ),
    "single": Play(BAT, GAIN, VALUE, "single|run", ATTACK),
    "two": Play(BAT, GAIN, VALUE, "couple|pair of runs", ATTACK),
    "three": Play(BAT, GAIN, VALUE, "runs", ATTACK, True),
    "four": Play(BAT, "hits|collects|picks up", HIT, "four|boundary", ATTACK),
    "six": Play(BAT, "hits|launches", HIT, "six|maximum", ATTACK),
    "wicket": Play(
        FIELD,
        "claims|secures|earns",
        "big|welcome|valuable|fine|precious",
        "wicket",
        FIELD,
    ),
    "wide": Play(BOWL, BOWLS, "costly|wayward|frustrating|loose", "wide", ATTACK),
    "no-ball": Play(BOWL, BOWLS, "costly|frustrating|poor", "no-ball", ATTACK),
    "bye": Play(ATTACK, GAIN, VALUE, "bye", ATTACK),
    "leg bye": Play(ATTACK, GAIN, VALUE, "leg bye", ATTACK),
    "extras": Play(ATTACK, GAIN, VALUE, "extras", ATTACK, True),
}


def category(ball):
    ex = ball["extraRuns"]
    if ball["wicket"]:
        return "wicket"
    if ball["batterRuns"]:
        return {1: "single", 2: "two", 3: "three", 4: "four", 6: "six"}[
            ball["batterRuns"]
        ]
    if ball["extras"] > 1:
        return "extras"
    for key, label in (
        ("wd", "wide"),
        ("nb", "no-ball"),
        ("byes", "bye"),
        ("legByes", "leg bye"),
    ):
        if ex[key]:
            return label
    return "dot"


def syntax(kind, avoid=""):
    """Compile both the llama.cpp grammar and the independent full-line check.

    The model composes a subject, action, assessment and optional qualification.
    No event IDs, player slots, scores or unrestricted strings enter the grammar.
    """
    play = PLAYS[kind]
    rules = []
    patterns = {}

    def word(name, choices):
        values = choices.split("|")
        alternatives = [
            v for v in values if " " + v + " " not in " " + avoid.lower() + " "
        ]
        values = alternatives or values
        rules.append(name + " ::= " + " | ".join(json.dumps(v) for v in values))
        patterns[name] = "(?:" + "|".join(map(re.escape, values)) + ")"

    def phrase(name, *sequences):
        grammar, check = [], []
        for parts in sequences:
            grammar.append(
                " ".join(k if k in patterns else json.dumps(k) for k in parts)
            )
            check.append("".join(patterns.get(k, re.escape(k)) for k in parts))
        rules.append(name + " ::= " + " | ".join(grammar))
        patterns[name] = "(?:" + "|".join(check) + ")"

    word("subject", play.subject)
    word("verb", play.verbs)
    word("quality", play.adjectives)
    word("noun", play.nouns)
    word("emphasis", "really|very")
    word("finish", ".|!")
    if kind in ("six", "four", "two", "leg bye", "dot", "wicket"):
        phrase("description", ("quality",))
    else:
        phrase("description", ("quality",), ("emphasis", " ", "quality"))
    if play.plural:
        word(
            "lead",
            "Three|That's three" if kind == "three" else "Some|Those are|These are",
        )
        article = "three " if kind == "three" else ""
    else:
        word("lead", "A|What a|That's a|It's a")
        article = "a "
    phrase("object", ("description", " ", "noun"))
    phrase("action", ("The ", "subject", " ", "verb", " " + article, "object"))
    # A wide is costly for the bowling side, never for its beneficiary.
    side = FIELD if kind in ("no-ball", "wide") else play.beneficiary
    word("side", side)
    phrase("reaction", ("lead", " ", "object", " for the ", "side"))
    # Vary syntax as well as vocabulary. Never offer a list of final sentences.
    starts = [("action", "finish"), ("reaction", "finish")]
    if kind in ("single", "two", "three", "four", "six", "bye", "leg bye", "extras"):
        word("count", "Three" if kind == "three" else "Some" if play.plural else "A")
        word("move", "nudge|move" if play.plural else "nudges|moves")
        word("score", "score|total")
        phrase(
            "progress",
            ("count", " ", "object", " ", "move", " the ", "score", " along"),
        )
        starts.append(("progress", "finish"))
    phrase("root", *starts)
    return "\n".join(reversed(rules)), re.compile(patterns["root"])


def request(ball, avoid=""):
    kind = category(ball)
    grammar, _ = syntax(kind, avoid)
    # Complex awards are narrated by the backend, not inferred by the model.
    facts = {"event": kind}
    return {
        "messages": [
            {
                "role": "system",
                "content": "Give one lively cricket reaction. Be concise. No names.",
            },
            {"role": "user", "content": json.dumps(facts, separators=(",", ":"))},
        ],
        "grammar": grammar,
        "cache_prompt": True,
        "temperature": 1.1,
        "top_p": 1.0,
        "max_tokens": 29,
        "seed": ball["seq"] % 2147483647,
    }


def bind(ball, text):
    if not isinstance(text, str) or len(text) > 110:
        return None
    if not syntax(category(ball))[1].fullmatch(text):
        return None
    # Rebuild the factual portion from the current event even on a cache hit.
    plain = match_call(ball)[1]
    if ball["wicket"] or ball["extras"] or "NOT_OUT" in ball["decisions"]:
        return plain + " " + text
    notes = plain.removeprefix(delivery(ball) + ".")
    return f"{ball['bowler']} to {ball['striker']}: {text}{notes}"
