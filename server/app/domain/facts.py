"""Grounded answer clauses. Model may phrase the sentence but cannot edit a clause."""

import re

from app.domain.cricket import TEAMS


def quantity(n: int, unit: str, plural: str | None = None) -> str:
    return f"{n} {unit if n == 1 else plural or unit + 's'}"


def best(c):
    if not c["bat"]:
        return "No batter has faced a ball yet"
    top = max(p["r"] for p in c["bat"].values())
    names = " and ".join(n for n, p in c["bat"].items() if p["r"] == top)
    return f"Highest score: {names} ({quantity(top, 'run')})"


def biggest(c, *, include_partial=False):
    done = c["legalBalls"] // 6
    overs = c["overs"] if include_partial else c["overs"][:done]
    if not overs:
        return "No recorded overs yet" if include_partial else "No completed overs yet"
    high = max(overs)
    nums = [str(i) for i, r in enumerate(overs, 1) if r == high]
    if include_partial:
        if len(overs) > done and overs[-1] == high:
            nums[-1] += " (partial)"
        if len(nums) == 1:
            return f"Over {nums[0]} leads with {quantity(high, 'run')}"
        return f"Overs {', '.join(nums)} lead with {quantity(high, 'run')} each"
    return f"Most runs in a completed over: {high} (over {', '.join(nums)})"


def highlights(c):
    return [
        f"{c.get('team', TEAMS[c['number'] - 1])} finished on {c['runs']}/{c['wickets']} in {c['legalBalls']} legal balls",
        best(c),
        biggest(c),
    ]


def facts(s, question):
    q = " ".join(question.lower().strip(" ?.!").split())
    # Full-match grammar prevents unsupported qualifiers and instructions.
    q = re.sub(
        r"^(?:please |tell me |show me |what is |what's |who is |who's |how many |how much |which is |give me |the )+",
        "",
        q,
    )
    q = re.sub(r" (?:so far|right now|in this innings|now)$", "", q)
    c = s["cards"][-1]
    prefix = f"Innings {c['number']} · "
    if re.fullmatch(
        r"top (?:scorer|score)|highest (?:run )?scorer|leading (?:run )?scorer|who (?:has )?scored (?:the )?most runs",
        q,
    ):
        answer = best(c)
    elif re.fullmatch(r"wickets?(?: (?:lost|down|fallen|have fallen|taken))?", q):
        answer = f"{quantity(c['wickets'], 'wicket')} lost"
    elif re.fullmatch(r"(?:current |batting )?partnership(?: runs)?", q):
        answer = (
            "Innings complete"
            if c["ended"]
            else f"Partnership: {quantity(c['partnership'][0], 'run')} in {quantity(c['partnership'][1], 'legal ball')}"
        )
    elif re.fullmatch(
        r"required (?:run )?rate|rrr|(?:remaining )?runs(?: (?:are )?(?:needed|left|remaining)(?: to win)?)?|target",
        q,
    ):
        if s["result"]:
            answer = s["result"]
        elif c["number"] == 1:
            answer = "There is no chase yet"
        else:
            target = s["cards"][0]["runs"] + 1
            need = target - c["runs"]
            left = 120 - c["legalBalls"]
            answer = f"Target {target}, {need} needed from {left} balls, required rate {6 * need / left:.2f} runs per over"
    elif re.fullmatch(r"(?:total )?(?:boundaries|sixes|fours)(?: hit)?", q):
        fours = sum(p["four"] for p in c["bat"].values())
        sixes = sum(p["six"] for p in c["bat"].values())
        split = f"{quantity(fours, 'four')} and {quantity(sixes, 'six', 'sixes')}"
        answer = (
            f"{quantity(fours + sixes, 'boundary', 'boundaries')} ({split})"
            if "boundaries" in q
            else split
        )
    elif re.fullmatch(r"extras(?: conceded)?", q):
        total = c["wd"] + c["nb"] + c.get("byes", 0) + c.get("legByes", 0)
        detail = f"{quantity(c['wd'], 'wide')} and {quantity(c['nb'], 'no-ball')}"
        if "byes" in c:
            detail += (
                f", {quantity(c['byes'], 'bye')}, {quantity(c['legByes'], 'leg-bye')}"
            )
        answer = f"{quantity(total, 'extra')} ({detail})"
    elif re.fullmatch(
        r"(?:highest|best|most expensive|highest scoring)(?: completed)? over", q
    ):
        answer = biggest(c)
    elif m := re.fullmatch(
        r"(?:runs (?:in )?(?:the )?)?last(?: ([1-9]|1\d|20))? overs?", q
    ):
        n = int(m[1] or 1)
        done = c["overs"][: c["legalBalls"] // 6]
        answer = (
            f"Last {n} completed over(s): {sum(done[-n:])} runs"
            if len(done) >= n
            else f"Only {len(done)} completed overs available"
        )
    else:
        return None
    return prefix + answer


def delivery(b):
    what = {
        "W": "bowled",
        "wd": "wide",
        "nb": "no-ball",
        "nb4": "four off a no-ball",
        "0": "dot ball",
        "1": "one run",
        "2": "two runs",
        "3": "three runs",
        "4": "four",
        "6": "six",
    }.get(b["outcome"])
    if b.get("decisions") is not None and not what:
        ex = b["extraRuns"]
        parts = []
        if ex["wd"]:
            parts.append(quantity(ex["wd"], "wide"))
        if ex["nb"]:
            parts.append("no-ball")
        if ex["byes"]:
            parts.append(quantity(ex["byes"], "bye"))
        if ex["legByes"]:
            parts.append(quantity(ex["legByes"], "leg-bye"))
        if b["batterRuns"]:
            parts.append(quantity(b["batterRuns"], "run") + " off the bat")
        if d := b.get("dismissal"):
            people = " / ".join(d["fielders"])
            parts.append(
                d["batter"] + " " + d["kind"] + (" by " + people if people else "")
            )
        if "NOT_OUT" in b["decisions"]:
            parts.append("not out, no run")
        what = ", ".join(parts)
    if not what:
        raise ValueError("Unknown outcome")
    return f"{b['bowler']} to {b['striker']}: {what}"
