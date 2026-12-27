"""T20 subset. Inputs are independent of the clock and the persistence layer."""

from copy import deepcopy

from random import Random

from app.domain.squads import PLAYERS, TEAMS, ROTATION, award
from app.domain.decisions import adjudicate, sample

LEGACY = ["Mumbai Waves", "Bengaluru Bolts"]


def innings(number):
    return dict(
        number=number,
        runs=0,
        legalBalls=0,
        wickets=0,
        wd=0,
        nb=0,
        bat={},
        bowl={},
        falls=[],
        pair=[0, 1],
        partnership=[0, 0],
        freeHit=False,
        overs=[],
        ended=False,
    )


def initial(cycle=1):
    return dict(cycle=cycle, cards=[innings(1)], result=None)


def window(state):
    c = state["cards"][-1]
    if state["result"]:
        return None
    if c["ended"]:
        return {"innings": 2, "over": 1}
    n = len(c["overs"])
    return {"innings": c["number"], "over": n + 1} if n < 20 else None


def draw(state, rng: Random):
    if state.get("upcoming"):
        state = start(state["upcoming"])
    if state.get("toss"):
        return sample(state, rng)
    c = state["cards"][-1]
    free = not c["ended"] and c["freeHit"]
    return rng.choices(
        ["0", "1", "2", "3", "4", "6", "W", "wd", "nb", "nb4"],
        [29, 34, 10, 1, 12, 5, 0 if free else 5, 3, 0.8, 0.2],
    )[0]


def legacy_advance(state, outcome):
    s = initial(state["cycle"] + 1) if state["result"] else deepcopy(state)
    if s["cards"][-1]["ended"]:
        s["cards"].append(innings(2))
    c = s["cards"][-1]
    i, b = c["number"], c["legalBalls"]
    team, field = PLAYERS[i - 1], PLAYERS[2 - i]
    over = b // 6 + 1
    if len(c["overs"]) < over:
        c["overs"].append(0)
    pair = c["pair"]
    striker, bowler = team[pair[0]], field[6 + (over - 1) % 5]
    for p in pair:
        c["bat"].setdefault(team[p], dict(r=0, b=0, four=0, six=0, out=None))
    bat = c["bat"][striker]
    bowl = c["bowl"].setdefault(bowler, dict(r=0, b=0, w=0))
    wd, nb, out = outcome == "wd", outcome.startswith("nb"), outcome == "W"
    legal = not (wd or nb)
    if c["freeHit"] and out:
        raise ValueError("bowled on a free hit")
    if not wd:
        c["freeHit"] = nb
    runs = int(outcome) if outcome.isdigit() else 4 if outcome == "nb4" else 0
    total = runs + int(not legal)
    c["runs"] += total
    c["wd"] += wd
    c["nb"] += nb
    c["legalBalls"] += legal
    c["overs"][-1] += total
    c["bowler"] = bowler
    bat["r"] += runs
    bat["b"] += not wd
    bat["four"] += runs == 4
    bat["six"] += runs == 6
    bowl["r"] += total
    bowl["b"] += legal
    bowl["w"] += out
    c["partnership"][0] += total
    c["partnership"][1] += legal
    if out:
        c["wickets"] += 1
        bat["out"] = "b " + bowler
        c["falls"].append([striker, c["runs"], c["legalBalls"]])
        c["partnership"] = [0, 0]
        pair[0] = c["wickets"] + 1
    if runs % 2:
        pair.reverse()
    completed = legal and b % 6 == 5
    if completed:
        pair.reverse()
    diff = c["runs"] - s["cards"][0]["runs"]
    c["ended"] = c["wickets"] == 10 or c["legalBalls"] == 120 or (i == 2 and diff > 0)
    if c["ended"] and i == 2:
        s["result"] = (
            f"{LEGACY[1]} won by {10 - c['wickets']} wicket(s)"
            if diff > 0
            else "Match tied"
            if diff == 0
            else f"{LEGACY[0]} won by {-diff} run(s)"
        )
    c["active"] = [] if c["ended"] else [team[x] for x in pair]
    for name in c["active"]:
        c["bat"].setdefault(name, dict(r=0, b=0, four=0, six=0, out=None))
    event = dict(
        type="ball",
        matchId="demo",
        cycle=s["cycle"],
        innings=i,
        over=over,
        ballInOver=b % 6 + 1,
        outcome=outcome,
        legal=legal,
        batterRuns=runs,
        extras=int(not legal),
        totalRuns=total,
        wicket=out,
        striker=striker,
        bowler=bowler,
        score={k: c[k] for k in ("runs", "legalBalls", "wickets")},
        overRuns=c["overs"][-1],
        complete=completed,
        ended=c["ended"],
        result=s["result"],
        window=window(s),
    )
    # Only changed scorecard rows travel with the live event.
    event["patch"] = dict(
        bat={k: c["bat"][k] for k in [striker, *c["active"]]},
        bowl={bowler: bowl},
        active=c["active"],
        partnership=c["partnership"],
        wd=c["wd"],
        nb=c["nb"],
        freeHit=c["freeHit"],
    )
    return s, event


def batter():
    return dict(r=0, b=0, four=0, six=0, out=None)


def opening(info, i):
    t = (info["first"] + i - 2) % 2
    batters = [p["name"] for p in info["teams"][t]["xi"][:2]]
    bowler = info["teams"][1 - t]["xi"][ROTATION[0]]["name"]
    return dict(
        innings(i),
        team=info["order"][i - 1],
        bowler=bowler,
        active=batters,
        bat={p: batter() for p in batters},
        byes=0,
        legByes=0,
        wideBalls=0,
        dismissals=[],
        overConceded=0,
        fielding=info["order"][2 - i],
    )


def start(info, previous=None):
    return dict(
        cycle=info["cycle"],
        cards=[opening(info, 1)],
        toss=info,
        previous=previous,
        result=None,
        phase="toss",
    )


def recap(state):
    return dict(
        cycle=state["cycle"],
        result=state["result"],
        scores=[
            dict(
                team=c.get("team", TEAMS[c["number"] - 1]),
                runs=c["runs"],
                wickets=c["wickets"],
            )
            for c in state["cards"]
        ],
        player=state.get("playerOfMatch"),
        ballsLeft=state.get("ballsLeft"),
    )


def advance(state, outcome):
    if state["result"] and state.get("upcoming"):
        state = start(state["upcoming"], recap(state))
    if not state.get("toss"):
        return legacy_advance(state, outcome)
    if state["result"]:
        raise ValueError("Next toss required")
    info = state["toss"]
    # Only mutate a copy of the open innings. Completed cards and squads are immutable.
    cards = list(state["cards"])
    if cards[-1]["ended"]:
        cards.append(opening(info, 2))
    else:
        cards[-1] = deepcopy(cards[-1])
    s = dict(state, cards=cards)
    c = cards[-1]
    i, b = c["number"], c["legalBalls"]
    t = (info["first"] + i - 2) % 2
    team = [p["name"] for p in info["teams"][t]["xi"]]
    field = [p["name"] for p in info["teams"][1 - t]["xi"]]
    over = b // 6 + 1
    bowler = field[ROTATION[over - 1]]
    first = not c["overs"]
    if len(c["overs"]) < over:
        c["overs"].append(0)
        c["overConceded"] = 0
    target = cards[0]["runs"] + 1 if i == 2 else None
    call = adjudicate(
        outcome, c["freeHit"], target - c["runs"] if target else None, field, bowler
    )
    ex = call["extras"]
    wide = bool(ex["wd"])
    legal = not (wide or ex["nb"])
    kind = call["kind"]
    charged = bool(kind and kind != "run out")
    runs = call["bat"]
    total = runs + sum(ex.values())
    conceded = total - ex["byes"] - ex["legByes"]
    pair = c["pair"]
    striker, other = (team[x] for x in pair)
    bat = c["bat"][striker]
    bowl = c["bowl"].setdefault(bowler, dict(r=0, b=0, w=0, m=0, streak=0))
    c["bowler"] = bowler
    bat["r"] += runs
    bat["b"] += not wide
    bat["four"] += runs == 4
    bat["six"] += runs == 6
    bowl["r"] += conceded
    bowl["b"] += legal
    bowl["w"] += charged
    bowl["streak"] = bowl["streak"] + 1 if charged else 0
    c["overConceded"] += conceded
    c["runs"] += total
    c["overs"][-1] += total
    c["legalBalls"] += legal
    c["wideBalls"] += wide
    for k, n in ex.items():
        c[k] += n
    c["partnership"][0] += total
    c["partnership"][1] += legal
    completed = legal and b % 6 == 5
    marks = []
    if bat["r"] // 50 > (bat["r"] - runs) // 50:
        label = {1: "Fifty", 2: "Century"}.get(bat["r"] // 50, "Milestone")
        marks.append(f"{label} · {striker} moves to {bat['r']} runs")
    stand = c["partnership"][0]
    if stand // 50 > (stand - total) // 50:
        marks.append(
            f"{stand // 50 * 50}-run partnership ({stand} off {c['partnership'][1]} legal balls)"
        )
    out = None
    if kind:
        end = int(call["nonStriker"])
        who = team[pair[end]]
        names = call["fielders"]
        out = dict(
            kind=kind,
            batter=who,
            bowler=bowler,
            credited=charged,
            fielders=names,
            over=over,
            completed=call["completed"],
            keeper=field[4],
        )
        c["dismissals"].append(out)
        c["bat"][who]["out"] = (
            "run out (" + " / ".join(names) + ")"
            if not charged
            else {
                "caught": "c " + "".join(names) + " b ",
                "caught and bowled": "c & b ",
                "stumped": "st " + field[4] + " b ",
                "lbw": "lbw b ",
                "hit wicket": "hit wicket b ",
            }.get(kind, "b ")
            + bowler
        )
        c["wickets"] += 1
        c["falls"].append([who, c["runs"], c["legalBalls"]])
        c["partnership"] = [0, 0]
        pair[end] = c["wickets"] + 1
        if charged and bowl["w"] in (3, 5):
            marks.append(f"{bowl['w']} wickets for {bowler}")
        if bowl["streak"] == 3:
            marks.append(f"Hat-trick for {bowler}")
    if (call["completed"] + int(kind == "run out") + int(completed)) % 2:
        pair.reverse()
    if completed and c["overConceded"] == 0:
        bowl["m"] += 1
        marks.append(f"Maiden over from {bowler}")
    if completed and over == 6:
        marks.append("Powerplay complete")
    won = target is not None and c["runs"] >= target
    c["ended"] = c["wickets"] >= 10 or c["legalBalls"] == 120 or won
    c["freeHit"] = not c["ended"] and bool(ex["nb"] or wide and c["freeHit"])
    c["active"] = [] if c["ended"] else [team[x] for x in pair]
    for name in c["active"]:
        c["bat"].setdefault(name, batter())
    s["phase"] = "first" if i == 1 else "second"
    if c["ended"]:
        marks.append("Innings complete")
        s["phase"] = "break" if i == 1 else "complete"
        if i == 2:
            diff = cards[0]["runs"] - c["runs"]
            s["result"] = (
                f"{c['team']} won by {10 - c['wickets']} wicket(s)"
                if won
                else "Match tied"
                if diff == 0
                else f"{cards[0]['team']} won by {diff} run(s)"
            )
            s["playerOfMatch"] = award(cards)
            if won:
                marks.append("Target reached")
                s["ballsLeft"] = 120 - c["legalBalls"]
    # Persist the scored outcome, never the unplayed part of a winning run.
    if won:
        if wide:
            outcome = "wd" + (str(total - 1) if total > 1 else "")
        else:
            prefix = "nb" if ex["nb"] else ""
            prefix += "lb" if ex["legByes"] else "b" if ex["byes"] else ""
            outcome = prefix + (str(total - ex["nb"]) if total > ex["nb"] else "")
    event = dict(
        type="ball",
        matchId="demo",
        cycle=s["cycle"],
        innings=i,
        over=over,
        ballInOver=b % 6 + 1,
        outcome=outcome,
        legal=legal,
        batterRuns=runs,
        extras=sum(ex.values()),
        extraRuns=ex,
        totalRuns=total,
        wicket=bool(kind),
        dismissal=out,
        decisions=call["signals"],
        milestones=marks,
        phase=s["phase"],
        stage="Powerplay"
        if over <= 6
        else "Middle overs"
        if over <= 15
        else "Death overs",
        striker=striker,
        nonStriker=other,
        bowler=bowler,
        team=c["team"],
        score={k: c[k] for k in ("runs", "legalBalls", "wickets")},
        overRuns=c["overs"][-1],
        complete=completed,
        ended=c["ended"],
        result=s["result"],
        window=window(s),
    )
    if first and i == 1:
        event.update(toss=info, previous=s["previous"])
    if target:
        event["target"] = target
    if s["result"]:
        event["recap"] = recap(s)
    event["patch"] = dict(
        bat={k: c["bat"][k] for k in [striker, other, *c["active"]]},
        bowl={bowler: bowl},
        **{
            k: c[k]
            for k in (
                "active",
                "partnership",
                "wd",
                "nb",
                "byes",
                "legByes",
                "wideBalls",
                "freeHit",
            )
        },
    )
    return s, event
