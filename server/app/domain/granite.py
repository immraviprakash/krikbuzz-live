"""Short Workers AI reactions. No score, player or free-form prompt from a fan."""

import re

from app.domain import reaction
from app.domain.facts import delivery
from app.domain.intelligence import match_call

TIMEOUT = 7
PROMPT = "Cricket commentary. Write only: {lead}<quality> <event>! Choose one listed quality. Copy event exactly."
EVENTS = {
    "dot": "dot ball",
    "single": "single",
    "two": "couple",
    "three": "three",
    "four": "four",
    "six": "six",
    "wicket": "wicket",
    "wide": "wide",
    "no-ball": "no-ball",
    "bye": "bye",
    "leg bye": "leg bye",
    "extras": "extras",
}


def payload(ball):
    kind = reaction.category(ball)
    lead = ("What a ", "A ", "That's a ")[ball["seq"] % 3]
    if kind == "extras":
        lead = "Some "
    return {"reaction": kind, "lead": lead}


def cue(kind):
    choices = reaction.PLAYS[kind].adjectives.replace("|", ", ")
    return f"Event: {EVENTS[kind]}\nQuality: {choices}"


def rejection(text, kind):
    play = reaction.PLAYS[kind]
    if not isinstance(text, str) or len(text) > 62:
        return "format"
    qualities = play.adjectives
    name = re.escape(EVENTS[kind])
    if not re.fullmatch(
        rf"(?:what a |a |that's a |some )?(?:{qualities}) {name}[!.]?",
        text,
        re.I | re.ASCII,
    ):
        return "unsupported_reaction"
    return None


def bind(ball, text):
    if rejection(text, reaction.category(ball)):
        return None
    facts = match_call(ball)[1]
    if ball["wicket"] or ball["extras"] or "NOT_OUT" in ball["decisions"]:
        return facts + " " + text
    # Avoid repeating "six ... six" on a straightforward scoring shot.
    notes = facts.removeprefix(delivery(ball) + ".")
    return f"{ball['bowler']} to {ball['striker']}: {text}{notes}"
