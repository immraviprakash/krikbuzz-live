"""Adjudicate supported physical outcomes. Codes are persisted for exact replay."""

import re
from app.domain.squads import ROTATION

OUTS = {
    "W": "bowled",
    "c": "caught",
    "cb": "caught and bowled",
    "lbw": "lbw",
    "st": "stumped",
    "hw": "hit wicket",
    "ro": "run out",
}


def sample(state, rng):
    c = state["cards"][-1]
    start = c["ended"]
    side = 2 if start else c["number"]
    ball = 0 if start else c["legalBalls"]
    free = not start and c["freeHit"]
    teams = state["toss"]["teams"]
    batting = (state["toss"]["first"] + side - 2) % 2
    bat = teams[batting]["xi"][0 if start else c["pair"][0]]
    slot = ROTATION[ball // 6]
    bowler = teams[1 - batting]["xi"][slot]
    edge = (bat["batting"] - bowler["bowling"]) / 100
    mark = rng.choices(
        (
            "0",
            "1",
            "2",
            "3",
            "4",
            "6",
            "out",
            "wd",
            "wd1",
            "wd4",
            "nb",
            "nb1",
            "nb4",
            "nb6",
            "b1",
            "lb1",
            "b4",
            "lb4",
            "nbb1",
            "appeal",
        ),
        (
            26 - 6 * edge,
            33,
            10,
            1,
            12 + 6 * edge,
            5 + 3 * edge,
            0.65 if free else 5 - 4 * edge,
            2.6,
            0.32,
            0.13,
            0.65,
            0.26,
            0.2,
            0.1,
            0.6,
            1.2,
            0.12,
            0.12,
            0.06,
            0.55,
        ),
    )[0]
    if mark == "wd" and not free and rng.random() < 0.03:
        return "wd:st"
    if mark != "out":
        return mark
    kind = "ro" if free else rng.choices(tuple(OUTS), (24, 43, 4, 12, 5, 1, 11))[0]
    if kind == "c":
        return f"c{rng.choice([n for n in range(11) if n != slot])}"
    if kind == "ro":
        return rng.choice(("0:roS", "1:roN", "1:roS", "0:roN", "lb1:roN"))
    return kind


def adjudicate(code, free, needed, field, bowler):
    # A run-out models a failed additional run AFTER crossing. S/N identifies
    # the original striker/non-striker, never a model-selected player.
    base, _, out = code.partition(":")
    # A late no-ball call revokes a prior wide signal.
    if base == "wd+nb":
        base = "nb"
    if ":" in code and not out:
        raise ValueError("Missing dismissal")
    if base in OUTS or re.fullmatch(r"c(?:[0-9]|10)", base):
        if out:
            raise ValueError("Two dismissals")
        base, out = "0", base
    if not re.fullmatch(
        r"[012346]|wd[124]?|nb(?:[1246]|l?b[124])?|l?b[124]|appeal", base
    ):
        raise ValueError("Unknown delivery")
    nb = int(base.startswith("nb"))
    wd = int(not nb and base.startswith("wd"))
    rest = base[2:] if nb or wd else base
    runs = int(rest[-1]) if rest and rest[-1].isdigit() else 0
    bye = rest.startswith("b")
    leg = rest.startswith("lb")
    kind = (
        "ro"
        if out in ("roS", "roN")
        else "c"
        if out.startswith("c") and out[1:].isdigit()
        else out
    )
    if kind and (kind not in OUTS or kind == "ro" and out not in ("roS", "roN")):
        raise ValueError("Unknown dismissal")
    if kind and (
        (free or nb)
        and kind != "ro"
        or wd
        and kind not in ("ro", "st", "hw")
        or runs >= 4
        or kind != "ro"
        and runs
        or base == "appeal"
    ):
        raise ValueError("Illegal dismissal")
    if kind == "c" and (
        not re.fullmatch(r"c(?:[0-9]|10)", out) or field[int(out[1:])] == bowler
    ):
        raise ValueError("Invalid catcher")
    # A penalty can end a chase before a hit, any completed runs or dismissal.
    # Boundaries count in full unless the mandatory extra won the match first.
    if needed is not None:
        if needed <= wd + nb:
            runs = 0
        elif runs < 4:
            runs = min(runs, needed - wd - nb)
        if wd + nb + runs >= needed:
            kind = ""
    extras = dict(
        wd=wd * (1 + runs), nb=nb, byes=runs if bye else 0, legByes=runs if leg else 0
    )
    bat = 0 if wd or bye or leg else runs
    fielders = []
    if kind == "c":
        fielders = [field[int(out[1:])]]
    elif kind == "st":
        fielders = [field[4]]
    elif kind == "cb":
        fielders = [bowler]
    elif kind == "ro":
        fielders = [field[2], field[4]]
    signals = []
    if free:
        signals.append("FREE_HIT")
    if nb:
        signals.append("NO_BALL")
    if wd:
        signals.append("WIDE")
    if bye and runs:
        signals.append("BYE")
    if leg and runs:
        signals.append("LEG_BYE")
    if runs >= 4:
        signals.append("SIX" if runs == 6 else "FOUR")
    if kind:
        signals.append("OUT")
    if base == "appeal":
        signals.append("NOT_OUT")
    return dict(
        bat=bat,
        extras=extras,
        signals=signals,
        completed=runs if runs < 4 else 0,
        fielders=fielders,
        kind=OUTS.get(kind),
        nonStriker=out == "roN",
    )
