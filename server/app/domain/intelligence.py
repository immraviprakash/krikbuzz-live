"""Read-only cricket narration. Inputs are committed events or a single snapshot.

The renderer may choose among complete lines. It cannot recombine names,
statistics, scores or events from different lines.
"""

from dataclasses import dataclass
import re

from app.domain.cricket import TEAMS
from app.domain.facts import best, biggest, delivery, facts, quantity
from app.domain.questions import (
    normalize_question,
    public_intent,
    requested_innings,
    supported_vocabulary,
    without_innings,
)


class Refusal(str):
    """Unsupported or ambiguous question. Preserve the public text response."""


class NoData(str):
    """Recognized intent, but the requested event or statistic is unavailable."""


def notation(legal: int) -> str:
    return f"{legal // 6}.{legal % 6}"


def rate(runs: int, balls: int, factor: int = 6) -> str:
    return f"{factor * runs / balls:.2f}" if balls else "not available yet"


def team(card):
    return card.get("team", TEAMS[card["number"] - 1])


def score(card):
    return f"{team(card)} {card['runs']}/{card['wickets']} in {notation(card['legalBalls'])} overs"


@dataclass(frozen=True, slots=True)
class Context:
    """Wrap the bounded source snapshot. No clock or subsequent state reads."""

    cycle: int
    card: dict
    first: dict
    result: str | None
    balls: tuple[dict, ...]

    @classmethod
    def build(cls, state, balls, innings):
        card = state["cards"][innings - 1]
        rows = tuple(
            b for b in balls if b["cycle"] == state["cycle"] and b["innings"] == innings
        )
        return cls(state["cycle"], card, state["cards"][0], state["result"], rows)

    @property
    def target(self):
        return self.first["runs"] + 1 if self.first["ended"] else None

    @property
    def remaining(self):
        return max(0, 120 - self.card["legalBalls"])

    def chase(self) -> str:
        c = self.card
        if c["number"] == 1:
            if self.target:
                return f"{c.get('fielding', TEAMS[1])} need {self.target} to win."
            return NoData("There is no chase yet.")
        if self.result:
            return self.result + "."
        need = max(0, self.target - c["runs"])
        if not self.remaining:
            return f"Target {self.target}. No legal balls remaining."
        return (
            f"Target {self.target}. {team(c)} need {need} from {quantity(self.remaining, 'ball')} "
            f"with {quantity(10 - c['wickets'], 'wicket')} in hand. "
            f"Required rate {rate(need, self.remaining)}, current rate {rate(c['runs'], c['legalBalls'])}."
        )


def commentary(ball: dict, recent: list[dict]) -> list[str]:
    """Describe only this delivery and its committed predecessors."""
    batter, bowler = ball["striker"], ball["bowler"]
    outcome, runs = ball["outcome"], ball["batterRuns"]
    patch, s = ball["patch"], ball["score"]
    name = ball.get("team", TEAMS[ball["innings"] - 1])
    if "decisions" in ball:
        return match_call(ball)
    line = {
        "W": f"{bowler} bowls {batter}",
        "wd": f"{bowler} sends down a wide to {batter}",
        "nb": f"No-ball from {bowler} to {batter}",
        "nb4": f"Four for {batter} off a no-ball from {bowler}",
        "0": f"No run for {batter} against {bowler}",
        "1": f"{batter} takes a single off {bowler}",
        "2": f"Two for {batter} off {bowler}",
        "3": f"{batter} takes three off {bowler}",
        "4": f"Four for {batter} off {bowler}",
        "6": f"{batter} hits {bowler} for six",
    }[outcome]
    prev = [
        b
        for b in recent
        if b["cycle"] == ball["cycle"] and b["innings"] == ball["innings"]
    ]
    last = prev[-1] if prev else {}
    total = patch["bat"][batter]["r"]
    stand = patch["partnership"][0]
    marker = ""
    if ball["result"]:
        marker = ball["result"]
    elif ball["ended"]:
        marker = f"{name} finish on {s['runs']}/{s['wickets']}"
    elif ball["wicket"]:
        label = "Back-to-back wickets" if last.get("wicket") else "Wicket"
        marker = f"{label} at {s['runs']}/{s['wickets']}"
    elif total // 50 > (total - runs) // 50:
        marker = f"{batter} moves to {total} runs"
    elif patch["freeHit"]:
        marker = "Free hit next"
    elif ball["innings"] == 2 and ball.get("target") and s["legalBalls"] >= 96:
        marker = (
            f"{ball['target'] - s['runs']} needed from {120 - s['legalBalls']} balls"
        )
    elif runs in (4, 6) and last.get("batterRuns") in (4, 6):
        marker = f"Consecutive boundaries for {name}"
    elif outcome == "0" and last.get("outcome") == "0":
        marker = "Another dot ball"
    elif stand // 50 > (stand - ball["totalRuns"]) // 50:
        marker = f"The partnership reaches {stand}"
    elif ball["complete"]:
        marker = f"{ball['overRuns']} from over {ball['over']}"
    elif (
        runs in (4, 6)
        and len(prev) >= 2
        and all(b["outcome"] == "0" for b in prev[-2:])
    ):
        marker = "That breaks the run of dots"
    ending = f". {marker}." if marker else "."
    plain = delivery(ball) + ending
    vivid = line + ending
    # Deterministic variation stays identical on replay.
    if marker or (ball["ballInOver"] + ball["over"]) % 2:
        return [vivid, plain]
    return [plain, vivid]


def leaders(rows: dict, key: str) -> list[str]:
    maximum = max((p[key] for p in rows.values()), default=None)
    return sorted(n for n, p in rows.items() if p[key] == maximum)


def bowling(card):
    rows = card["bowl"]
    names = leaders(rows, "w")
    if not names:
        return "No bowling figures yet", None
    # Prefer fewer runs conceded for equal wickets. Preserve genuine ties.
    fewest = min(rows[n]["r"] for n in names)
    names = [n for n in names if rows[n]["r"] == fewest]
    w = rows[names[0]]["w"]
    text = f"Best bowling by wickets then runs conceded — {' and '.join(names)} ({w}/{fewest})"
    return text, names[0] if len(names) == 1 else None


def summary(cards: list[dict], result: str | None) -> list[str]:
    """One frozen innings or a finished match, never an in-progress projection."""
    if not cards or not all(c["ended"] for c in cards):
        raise ValueError("A summary requires completed innings")
    if len(cards) == 1:
        c = cards[0]
        opening = f"{team(c)} finished on {c['runs']}/{c['wickets']} in {notation(c['legalBalls'])} overs"
        if c["number"] == 1:
            opening += f", setting {c.get('fielding', TEAMS[1])} {c['runs'] + 1} to win"
        # Even a wide can finish a chase before anyone has faced a ball.
        batting = best(c)
        if c["runs"] and c["runs"] == c["wd"] + c["nb"] + c.get("byes", 0) + c.get(
            "legByes", 0
        ):
            batting = f"Extras: {quantity(c['wd'], 'wide')} and {quantity(c['nb'], 'no-ball')}"
            if c.get("byes") or c.get("legByes"):
                batting += f", {quantity(c['byes'], 'bye')} and {quantity(c['legByes'], 'leg-bye')}"
        figures = bowling(c)[0]
        over = biggest(c, include_partial=c["legalBalls"] < 6)
        return [
            f"{opening}. {batting}. {figures}. {over}.",
            f"{opening}. {over}. {batting}. {figures}.",
        ]
    if len(cards) != 2 or not result:
        raise ValueError("A match summary requires the result")
    a, b = cards
    recap = f"{score(a)}. Chasing {a['runs'] + 1}, {score(b)}."
    bat = {**a["bat"], **b["bat"]}
    bowl = {**a["bowl"], **b["bowl"]}
    notes = f"{best({'bat': bat})}. {bowling({'bowl': bowl})[0]}."
    if b["falls"]:
        who, at, balls = b["falls"][-1]
        notes += f" {who} fell at {at}/{b['wickets']} after {notation(balls)} overs."
    elif b["overs"]:
        notes += f" {team(b)} scored {b['overs'][-1]} in over {len(b['overs'])}."
    return [f"{result}. {recap} {notes}", f"{recap} {result}. {notes}"]


def history(ctx: Context, q: str) -> str | None:
    c = ctx.card
    done = c["legalBalls"] // 6
    if re.search(r"\b(?:last|previous|latest|recent) wicket\b", q):
        if not c["falls"]:
            return "No wickets yet."
        who, r, b = c["falls"][-1]
        return f"{who} was out at {r}/{c['wickets']} after {notation(b)} overs."
    if m := re.search(
        r"\b(?:last|previous|latest|recent) (?:([1-9]|1\d|20) )?(?:balls?|deliver(?:y|ies))\b",
        q,
    ):
        n = int(m[1] or 1)
        rows = ctx.balls[-n:]
        if not rows:
            return NoData("No recorded deliveries yet.")
        return (
            ". ".join(
                f"{b['over'] - 1}.{b['ballInOver']} · {delivery(b)}" for b in rows
            )
            + "."
        )
    if m := re.search(r"\b(?:at |ball |delivery )(\d{1,2})\.([1-6])\b", q):
        rows = [
            b
            for b in ctx.balls
            if b["over"] == int(m[1]) + 1 and b["ballInOver"] == int(m[2])
        ]
        return (
            ". ".join(delivery(b) for b in rows) + "."
            if rows
            else NoData("No such recorded delivery.")
        )
    if m := re.search(
        r"\b(?:last|previous|past) (?:([1-9]|1\d|20) )?(?:completed )?overs?\b", q
    ):
        n = int(m[1] or 1)
        if done < n:
            return NoData(f"Only {done} completed overs available.")
        if n > 1:
            totals = c["overs"][done - n : done]
            wickets = sum(done - n < over <= done for over in wicket_overs(c))
            return (
                f"Last {n} completed overs · {quantity(sum(totals), 'run')} "
                f"({', '.join(map(str, totals))}), {quantity(wickets, 'wicket')}."
            )
        number = done
    elif m := re.search(r"\bover (\d{1,2})\b", q):
        number = int(m[1])
    elif re.search(r"\b(?:this|current) over\b", q):
        number = done + 1
    else:
        return None
    if not 1 <= number <= len(c["overs"]):
        return NoData("No such recorded over.")
    rows = [b for b in ctx.balls if b["over"] == number]
    wickets = wicket_overs(c).count(number)
    outcomes = ", ".join(delivery(b).split(": ")[1] for b in rows)
    label = " (partial)" if number > done else ""
    detail = f" {rows[0]['bowler']} — {outcomes}." if rows else ""
    return (
        f"Over {number}{label} · {quantity(c['overs'][number - 1], 'run')}, {quantity(wickets, 'wicket')}."
        + detail
    )


def hypothetical(ctx: Context, q: str) -> str:
    c = ctx.card
    if c["ended"]:
        return NoData("This innings is already complete.")
    m = re.search(
        r"\b(?:(\d+|a|another) )?(sixes|six|fours?|singles?|dots?|wickets?)\b", q
    )
    if not m or re.search(r"\b(and|then|or|without|not|no|per|need)\b", q):
        return Refusal(
            "Try a specific scenario, such as two sixes on the next two legal balls."
        )
    count = 1 if m[1] in (None, "a", "another") else int(m[1])
    value = {"s": 6, "f": 4, "d": 0, "w": 0}[m[2][0]]
    if m[2].startswith("single"):
        value = 1
    losses = count if m[2].startswith("wicket") else 0
    if losses and c["freeHit"]:
        return "A bowled wicket is not possible on the pending free hit."
    if not 1 <= count <= ctx.remaining or losses > 10 - c["wickets"]:
        return "The innings would end before that scenario could finish."
    total = c["runs"] + count * value
    if ctx.target and total - value >= ctx.target:
        return "The chase would finish before the full sequence."
    left = ctx.remaining - count
    wickets = c["wickets"] + losses
    text = f"Hypothetically, {total}/{wickets} after {notation(120 - left)} overs."
    if ctx.target and total >= ctx.target:
        return text + " That would win the chase."
    if not left or wickets == 10:
        if not ctx.target:
            return text + f" The target would be {total + 1}."
        return text + (
            " That would tie the match."
            if total + 1 == ctx.target
            else " The chase would fall short."
        )
    if ctx.target:
        need = ctx.target - total
        return (
            text
            + f" {need} needed from {left} balls at {rate(need, left)} runs per over."
        )
    return text + f" {left} balls left."


UNSUPPORTED = Refusal(
    "I can only answer questions grounded in this fictional Krikbuzz match."
)
WORDS = "one two three four five six seven eight nine ten".split()


def player_line(c, name):
    if name in c["bat"]:
        p = c["bat"][name]
        status = f" Bowled by {p['out'][2:]}." if p["out"] else " Not out."
        return (
            f"{name} · {quantity(p['r'], 'run')} from {quantity(p['b'], 'ball')}, strike rate {rate(p['r'], p['b'], 100)}. "
            f"{quantity(p['four'] + p['six'], 'boundary', 'boundaries')} "
            f"({quantity(p['four'], 'four')}, {quantity(p['six'], 'six', 'sixes')}).{status}"
        )
    p = c["bowl"][name]
    return (
        f"{name} · {quantity(p['w'], 'wicket')} for {quantity(p['r'], 'run')} in {notation(p['b'])} overs, "
        f"economy {rate(p['r'], p['b'])}."
    )


def answer(
    state: dict, question: str, balls: list[dict], entity: str | None = None
) -> tuple[str, str | None, bool]:
    """Return verified text, a confirmed player for follow-ups, and phrasing eligibility."""
    q = normalize_question(question)

    def has(pattern):
        return re.search(r"\b(?:" + pattern + r")\b", q)

    current = state["cards"][-1]["number"]
    number = requested_innings(q, current)
    if not 1 <= number <= current:
        return NoData("That innings is not available yet."), None, False
    explicit_innings = has("innings")
    q = public_intent(q) or without_innings(q)
    ctx = Context.build(state, balls, number)
    c = ctx.card
    if detail := match_detail(state, c, q):
        return detail, None, False
    if not supported_vocabulary(q, c) or has(
        "last match|previous match|next match|next innings|next over|next wicket|winning score"
    ):
        return UNSUPPORTED, None, False
    q = re.sub(
        r"\b("
        + "|".join(WORDS)
        + r")(?= (?:balls?|deliver(?:y|ies)|(?:completed )?overs?|sixes|fours?|singles?|dots?|wickets?)\b)",
        lambda m: str(1 + WORDS.index(m[1])),
        q,
    )
    if has("if|suppose|hypothetically"):
        return hypothetical(ctx, q), None, False
    if has("next") and not has("free hit"):
        return UNSUPPORTED, None, False
    # The delivery lookup can describe an event or an over. It cannot
    # substitute that description for a historical leaderboard or scorecard.
    if has("after|before") and has("score|scorer|runs|wickets|rate|partnership"):
        return UNSUPPORTED, None, False
    if has("scorer|most runs|highest score|most wickets") and q not in (
        "top scorer",
        "most wickets",
    ):
        return UNSUPPORTED, None, False
    if has(r"(?:score|scorecard|rate|partnership) (?:at|on) (?:ball |delivery )?\d+"):
        return UNSUPPORTED, None, False
    names = [
        n for n in (*c["bat"], *c["bowl"]) if has(re.escape(n.split()[-1].casefold()))
    ]
    refers_to_player = has("he|his|him|their|they faced|that batter|that bowler")
    if (names or refers_to_player) and has(
        "last|previous|past|recent|latest|this over|current over|over [0-9]+"
    ):
        # The over lookup reports team totals, never a player's contribution.
        return UNSUPPORTED, None, False
    if text := history(ctx, q):
        player = (
            c["falls"][-1][0]
            if has("last wicket|previous wicket|latest wicket|recent wicket")
            and c["falls"]
            else None
        )
        return text, player, False
    # Never pass off current totals as a different time slice or a fan-supplied score.
    if (re.search(r"\d", q) and not has("over notation")) or (
        has("previous|past|recent|latest|last") and not has("bowled last|last five")
    ):
        return UNSUPPORTED, None, False
    if has(
        r"how (?:does|do|many balls in|many balls are in)|explain|what(?:'s| is) (?:a|an)|rule|why"
    ):
        if has("no[- ]balls?|free hit"):
            return (
                "A no-ball adds one extra and does not count as a legal delivery. The next legal delivery is a free hit.",
                None,
                False,
            )
        if has("wides?"):
            return (
                "A wide adds one extra without using a legal delivery or a ball faced.",
                None,
                False,
            )
        if has("overs?") and has("legal|many balls|notation|what is an"):
            return (
                "An over has six legal deliveries. At 12.4 overs, 12 × 6 + 4 = 76 legal balls have been bowled.",
                None,
                False,
            )
    if has(
        "summarize|summarise|summary|recap|match situation|how(?:'s| is) the match|match update"
    ):
        if c["ended"]:
            text = summary(
                state["cards"] if number == 2 and not explicit_innings else [c],
                state["result"],
            )[0]
        else:
            text = f"{score(c)}. {best(c)}. {bowling(c)[0]}. {ctx.chase()}"
        return text, None, True
    if q == "top scorer":
        names = leaders(c["bat"], "r")
        return best(c) + ".", names[0] if len(names) == 1 else None, False
    if q == "most wickets":
        if not c["wickets"]:
            return "No wickets yet.", None, False
        if not any(row["w"] for row in c["bowl"].values()):
            return "No bowler has taken a wicket yet.", None, False
        names = leaders(c["bowl"], "w")
        count = quantity(c["bowl"][names[0]]["w"], "wicket")
        if len(names) == 1:
            return f"{names[0]} leads with {count}.", names[0], False
        return f"{' and '.join(names)} lead with {count} each.", None, False
    if q == "highest scoring over":
        return biggest(c, include_partial=True) + ".", None, False
    if has("best bowling|leading bowler|best bowler|top bowler|wicket taker"):
        text, who = bowling(c)
        return text + ".", who, False
    follow_up = re.fullmatch(
        r"(?:(?:and|what about|how about) )?(?:the )?(?:strike rate|economy(?: rate)?|balls faced|figures|stats|numbers)"
        r"|(?:and|what about|how about) (?:how many )?(?:runs|boundaries|sixes|fours|wickets)",
        q,
    )
    if not names and (refers_to_player or follow_up):
        if number != current or entity not in c["bat"] and entity not in c["bowl"]:
            return Refusal("Which player do you mean?"), None, False
        names = [entity]
    if has("compare|better|faster|versus|vs|higher") or len(names) > 1:
        if not names and has("current batters|both batters|two batters"):
            names = c.get("active", [])
        if len(names) != 2:
            return Refusal("Which two players should I compare?"), None, False
        text = " ".join(player_line(c, n) for n in names)
        if has("strike rate") and all(
            n in c["bat"] and c["bat"][n]["b"] for n in names
        ):
            a, b = (c["bat"][n] for n in names)
            diff = a["r"] * b["b"] - b["r"] * a["b"]
            text += " " + (
                "Their strike rates are equal."
                if diff == 0
                else f"{names[int(diff < 0)]} has the higher strike rate."
            )
        return text, None, False
    if names:
        if (
            names[0] in c["bat"]
            and has("economy|bowling|wickets")
            or names[0] in c["bowl"]
            and has("strike rate|balls faced|batting|boundaries|fours|sixes")
        ):
            return UNSUPPORTED, None, False
        return player_line(c, names[0]), names[0], False
    if has("strike rate|economy|balls faced"):
        return Refusal("Which player do you mean?"), None, False
    if has(
        "on strike|striker|non[- ]striker|at the crease|current batters|batting now|who is batting|who's batting|batting team|team is batting"
    ):
        active = c.get("active", [])
        if not active:
            return (
                f"{team(c)} — "
                + (
                    "innings complete." if c["ended"] else "waiting for the first ball."
                ),
                None,
                False,
            )
        who = (
            active[1]
            if has("non[- ]striker")
            else active[0]
            if has("striker|on strike")
            else None
        )
        return (
            f"{team(c)} batting. {active[0]} on strike, {active[1]} at the other end.",
            who,
            False,
        )
    if has(
        "bowling team|team is bowling|who is bowling|who's bowling|current bowler|bowled last"
    ):
        n = c.get("bowler") if c["overs"] else None
        return (
            f"{c.get('fielding', TEAMS[2 - number])} bowling. "
            + (f"Last delivery by {n}." if n else "No deliveries yet."),
            n,
            False,
        )
    if has(
        "runs (?:do|does|needed|required|left|remaining|to win)|needs?|needed|required|rrr|target|chase|still win|can they win|how hard|equation"
    ):
        return (
            ctx.chase(),
            None,
            number == 2
            and bool(has("chase|still win|can they win|hard|pressure|tough")),
        )
    if has("momentum|how are they doing|last five"):
        recent = c["overs"][: c["legalBalls"] // 6][-5:]
        if not recent:
            return NoData("No completed overs yet."), None, False
        return (
            f"{quantity(sum(recent), 'run')} in the last {quantity(len(recent), 'completed over')} at {sum(recent) / len(recent):.2f} per over. "
            + ctx.chase(),
            None,
            True,
        )
    if has("run rate|crr|scoring rate"):
        text = f"Current run rate {rate(c['runs'], c['legalBalls'])}."
        return text if c["legalBalls"] else NoData(text), None, False
    if has("overs") and has("left|remain|remaining|available"):
        text = (
            "Innings complete."
            if c["ended"]
            else f"{notation(ctx.remaining)} overs remaining ({ctx.remaining} legal balls)."
        )
        return text, None, False
    if has("balls|deliveries") and has("left|remain|remaining|available"):
        return (
            (
                "Innings complete."
                if c["ended"]
                else f"{ctx.remaining} legal balls remaining."
            ),
            None,
            False,
        )
    if (
        has("balls bowled|legal deliveries|legal balls|balls completed")
        or q == "how many balls"
    ):
        return (
            f"{c['legalBalls']} legal deliveries ({notation(c['legalBalls'])} overs).",
            None,
            False,
        )
    if has("wickets") and has("in hand|left|remaining"):
        return f"{quantity(10 - c['wickets'], 'wicket')} in hand.", None, False
    if has("result|winning margin|who won|winner"):
        return (
            state["result"] or NoData("The match has no confirmed result yet."),
            None,
            False,
        )
    if has("free hit"):
        return (
            (
                "Free hit pending."
                if c["freeHit"] and not c["ended"]
                else "No free hit pending."
            ),
            None,
            False,
        )
    if has("dots?|dot balls"):
        return (
            quantity(
                sum(b["outcome"] in ("0", "appeal") for b in ctx.balls), "dot ball"
            )
            + ".",
            None,
            False,
        )
    if has("wides?|no[- ]balls?"):
        return (
            f"{quantity(c['wd'], 'wide')} and {quantity(c['nb'], 'no-ball')}.",
            None,
            False,
        )
    if has("score|scorecard|how many runs|overs completed|live update"):
        return score(c) + ".", None, False
    return (
        facts({**state, "cards": state["cards"][:number]}, q) or UNSUPPORTED,
        None,
        False,
    )


def wicket_overs(card):
    if "dismissals" in card:
        return [out["over"] for out in card["dismissals"]]
    return [(legal - 1) // 6 + 1 for _, _, legal in card["falls"]]


def match_call(ball):
    batter, bowler = ball["striker"], ball["bowler"]
    s = ball["score"]
    plain = delivery(ball) + "."
    line = {
        "0": f"No run for {batter} against {bowler}",
        "1": f"{batter} takes a single off {bowler}",
        "2": f"Two for {batter} off {bowler}",
        "3": f"{batter} takes three off {bowler}",
        "4": f"Four for {batter} off {bowler}",
        "6": f"{batter} hits {bowler} for six",
        "wd": f"Wide from {bowler} to {batter}. One extra for {ball['team']}",
        "nb": f"No-ball from {bowler} to {batter}. One extra",
        "nb4": f"{batter} hits four off a no-ball from {bowler}",
        "nb6": f"{batter} hits six off a no-ball from {bowler}",
    }.get(ball["outcome"], plain[:-1])
    if d := ball["dismissal"]:
        if not ball["extras"] and d["kind"] != "run out":
            call = d["kind"]
            if call in ("stumped", "caught"):
                call += " by " + d["fielders"][0]
            line = (
                f"{d['batter']} {call} "
                + ("by " if d["kind"] in ("bowled", "caught and bowled") else "off ")
                + bowler
            )
    notes = list(ball["milestones"])
    if ball["result"]:
        notes.append(
            ball["result"].replace("(s)", "s")
            if " by 1 " not in ball["result"]
            else ball["result"].replace("(s)", "")
        )
    elif ball["ended"]:
        notes.append(f"{ball['team']} finish on {s['runs']}/{s['wickets']}")
    elif ball["patch"]["freeHit"]:
        notes.append("Free hit next")
    elif ball["wicket"]:
        notes.append(f"Wicket at {s['runs']}/{s['wickets']}")
    elif ball.get("target") and s["legalBalls"] >= 96:
        notes.append(
            f"{ball['target'] - s['runs']} needed from {120 - s['legalBalls']} balls"
        )
    elif ball["complete"]:
        notes.append(f"{ball['overRuns']} from over {ball['over']}")
    suffix = "".join(" " + note + "." for note in notes)
    return [line + "." + suffix, plain + suffix]


def match_detail(state, c, q):
    if re.fullmatch(r"(?:who (?:is|was)|who's) (?:the )?player of the match", q):
        player = state.get("playerOfMatch") or (state.get("previous") or {}).get(
            "player"
        )
        if not player:
            return NoData("No Player of the Match confirmed yet.")
        n = state["cycle"] if state.get("playerOfMatch") else state["previous"]["cycle"]
        return f"Match {n} · Player of the Match: {player}."
    if re.fullmatch(r"who (?:took|made) (?:that|the|the last) catch", q):
        for out in reversed(c.get("dismissals", [])):
            if out["kind"].startswith("caught"):
                return f"{out['fielders'][0]} caught {out['batter']}."
        return NoData("No catch recorded in this innings.")
    if re.fullmatch(
        r"which bowlers? (?:has |have )?(?:completed|bowled) (?:4|four) overs", q
    ):
        names = [name for name, row in c["bowl"].items() if row["b"] == 24]
        return (
            ", ".join(names) + "."
            if names
            else NoData("Nobody has completed four overs yet.")
        )
    if (
        re.fullmatch(r"(?:how many )?wides?(?: have been bowled)?", q)
        and "wideBalls" in c
    ):
        return f"{quantity(c['wideBalls'], 'wide delivery', 'wide deliveries')} for {quantity(c['wd'], 'run')}."
    if re.fullmatch(r"is the next (?:ball|delivery) a free hit", q):
        return (
            "Yes, free hit next."
            if c["freeHit"] and not c["ended"]
            else "No free hit pending."
        )
    info = state.get("toss")
    if re.fullmatch(
        r"(?:who won (?:the )?toss|toss(?: result)?|why (?:is|are|did) (?:mumbai(?: waves)?|bengaluru(?: bulls)?) (?:bat|batting) first)",
        q,
    ):
        if not info:
            return NoData("No toss recorded for this match.")
        return f"Match {info['cycle']}: {info['winner']} won the toss and chose to {info['decision']} first. {info['order'][0]} bat first."
    if re.fullmatch(
        r"who(?: is|'s) (?:the )?(?:(?:mumbai|bengaluru) )?(?:captain|keeping wickets|wicketkeeper)(?: (?:for|of) (?:mumbai|bengaluru)(?: waves| bulls)?)?",
        q,
    ):
        if not info:
            return NoData("No designations recorded for this match.")
        role = "captain" if "captain" in q else "keeper"
        sides = info["teams"]
        if "mumbai" in q or "bengaluru" in q:
            sides = [side for side in sides if side["name"].split()[0].lower() in q]
        elif role == "keeper":
            sides = [
                side
                for side in sides
                if side["name"] == c["fielding"]
            ]
        return (
            "; ".join(
                side["name"] + " — " + next(p["name"] for p in side["xi"] if p[role])
                for side in sides
            )
            + "."
        )
