from datetime import datetime, timezone, timedelta
from random import Random
import pytest
from app.domain.squads import toss, TEAMS, PLAYERS, ROTATION
from app.domain.cricket import start, advance, draw, window, initial
from app.domain.intelligence import answer, commentary, summary


def opening(n=1, rng=None):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return start(toss(n, now, now + timedelta(seconds=2.5), rng or Random(n)))


def play(state, *codes):
    for code in codes:
        state, e = advance(state, code)
        assert all(commentary(e, []))
    return state, e


def test_match_rules_campaign():
    rng = Random(435)
    totals = {}
    count = 0
    kinds = set()
    for n in range(1, 1001):
        s = opening(n, rng)
        info = s["toss"]
        key = (info["winner"], info["decision"])
        totals[key] = totals.get(key, 0) + 1
        assert (info["order"][0] == key[0]) == (key[1] == "bat")
        for side in info["teams"]:
            xi = side["xi"]
            assert (
                len({p["id"] for p in xi})
                == len({p["name"] for p in xi})
                == len(xi)
                == 11
            )
            assert [
                sum(p[k] for p in xi) for k in ("captain", "vice", "keeper", "eligible")
            ] == [1, 1, 1, 6]
            assert all(
                xi[slot]["eligible"]
                and ROTATION.count(slot) <= 4
                and (not j or slot != ROTATION[j - 1])
                for j, slot in enumerate(ROTATION)
            )
        events = []
        while not s["result"]:
            before = s["cards"][-1]
            s, e = advance(s, draw(s, rng))
            c = s["cards"][-1]
            i = c["number"]
            field = PLAYERS[TEAMS.index(c["fielding"])]
            assert c["team"] == info["order"][i - 1]
            assert c["team"] != c["fielding"]
            assert e["bowler"] in field
            assert (
                c["legalBalls"]
                == (0 if before["ended"] else before["legalBalls"]) + e["legal"]
                <= 120
            )
            assert e["ballInOver"] in range(1, 7)
            assert (
                c["runs"]
                == sum(c["overs"])
                == sum(p["r"] for p in c["bat"].values())
                + c["wd"]
                + c["nb"]
                + c["byes"]
                + c["legByes"]
            )
            assert (
                sum(p["r"] for p in c["bowl"].values()) + c["byes"] + c["legByes"]
                == c["runs"]
            )
            assert sum(p["b"] for p in c["bat"].values()) == c["legalBalls"] + c["nb"]
            assert sum(p["b"] for p in c["bowl"].values()) == c["legalBalls"]
            assert max(p["b"] for p in c["bowl"].values()) <= 24
            assert sum(p["w"] for p in c["bowl"].values()) == sum(
                d["credited"] for d in c["dismissals"]
            )
            assert (
                c["wickets"]
                == len(c["falls"])
                == sum(bool(p["out"]) for p in c["bat"].values())
            )
            assert len(set(c["active"])) == (0 if c["ended"] else 2)
            assert not any(c["bat"][p]["out"] for p in c["active"])
            assert c["ended"] == (
                c["legalBalls"] == 120
                or c["wickets"] == 10
                or i == 2
                and c["runs"] > s["cards"][0]["runs"]
            )
            if d := e["dismissal"]:
                kinds.add(d["kind"])
                assert d["credited"] == (d["kind"] != "run out")
                assert set(d["fielders"]) <= set(field)
                if d["kind"] == "stumped":
                    assert d["fielders"] == [field[4]]
                if e["extraRuns"]["nb"] or "FREE_HIT" in e["decisions"]:
                    assert not d["credited"]
            phrase = commentary(e, [])[0]
            assert e["striker"] in phrase and e["bowler"] in phrase
            events.append(e)
        a, b = s["cards"]
        assert window(s) is None
        if a["runs"] == b["runs"]:
            assert s["result"] == "Match tied"
        elif a["runs"] > b["runs"]:
            assert s["result"] == f"{a['team']} won by {a['runs'] - b['runs']} run(s)"
        else:
            assert s["result"] == f"{b['team']} won by {10 - b['wickets']} wicket(s)"
            assert s["ballsLeft"] == 120 - b["legalBalls"]
        assert summary(s["cards"], s["result"])
        count += len(events)
        if n <= 10:
            replay = start(info)
            for ball in events:
                replay, got = advance(replay, ball["outcome"])
                assert ball == got
            assert replay == s
    assert len(totals) == 4 and len(kinds) == 7
    print("Campaign", count, totals, sorted(kinds))


@pytest.mark.parametrize(
    "code",
    ["W", "c0", "cb", "lbw", "hw", "st", "wd:st", "wd:hw", "nb:W", "nb:st", "wd:lbw"],
)
def test_prohibited(code):
    s, e = play(opening(), "wd+nb", "wd", "nb4")
    assert e["patch"]["freeHit"] and s["cards"][0]["wd"] == 1
    with pytest.raises(ValueError):
        advance(s, code)
    s, e = play(s, "0")
    assert "FREE_HIT" in e["decisions"] and not e["patch"]["freeHit"]


def test_ends_and_credits():
    s = opening()
    x, y = s["cards"][0]["active"]
    s, e = play(s, "wd1", "nb6", "nbb1", "lb4", "b1", "0:roN")
    assert (
        e["striker"] == y
        and e["dismissal"]["batter"] == x
        and e["patch"]["active"][1] == y
    )
    assert e["score"]["runs"] == 16
    assert e["patch"]["bowl"][e["bowler"]]["r"] == 10
    s, e = play(s, "0", "0", "c2")
    assert e["complete"] and e["patch"]["active"][0] == y
    s, e = play(s, "wd:st")
    assert e["dismissal"]["batter"] == y and e["over"] == 2 and not e["legal"]
    s, e = play(s, "nb:roS")
    assert not e["dismissal"]["credited"] and e["patch"]["freeHit"]


def test_milestones_and_chase():
    s, e = play(opening(), "b4", *(["0"] * 2 + ["W"] * 3))
    assert (
        "Hat-trick" in str(e["milestones"])
        and "Maiden" in str(e["milestones"])
        and "3 wickets" in str(e["milestones"])
    )
    s, e = play(s, *(["0"] * 6 + ["W"] * 2))
    assert "5 wickets" in str(e["milestones"])
    s, e = play(s, *(["0"] * 22))
    assert "Powerplay complete" in e["milestones"]
    s, e = play(opening(), *(["6"] * 5 + ["1"]) * 3, "6", "6")
    assert "partnership" in str(e["milestones"]) and "moves to 105" in str(
        e["milestones"]
    )
    s, e = play(opening(), *(["W"] * 10), "nb6")
    assert (
        e["outcome"] == "nb"
        and e["totalRuns"] == 1
        and not e["batterRuns"]
        and "Target reached" in e["milestones"]
    )
    with pytest.raises(ValueError):
        advance(s, "0")
    s, e = play(opening(), *(["W"] * 20))
    assert s["result"] == "Match tied"
    s, e = play(opening(), "1", *(["W"] * 10), "4")
    assert e["totalRuns"] == 4 and e["result"]


def test_result_answers_use_finished_toss_not_upcoming():
    s, e = play(opening(), "1", *(["W"] * 10), "4")
    s["upcoming"] = opening(2)["toss"]
    reply = answer(s, "Who won the toss?", [e])[0]
    assert reply.startswith("Match 1: " + s["toss"]["winner"])
    assert answer(s, "Who is the leading wicket-taker?", [e])[0] == answer(
        s, "most wickets", [e]
    )[0]


def test_match_facts():
    assert "No toss" in answer(initial(), "Who won the toss?", [])[0]
    s, e = play(opening(), "c0", "wd4", "nb")
    for question, word in [
        ("Who won the toss?", s["toss"]["winner"]),
        ("Why is Mumbai batting first?", s["toss"]["order"][0]),
        ("Who is the captain?", "V. Anand"),
        (
            "Who is keeping wickets?",
            s["toss"]["teams"][2 - s["toss"]["first"]]["xi"][4]["name"],
        ),
        ("Is the next delivery a free hit?", "Yes"),
        ("How many wides have been bowled?", "5 runs"),
        ("Which bowler has completed four overs?", "Nobody"),
        ("Who took that catch?", s["cards"][0]["dismissals"][0]["fielders"][0]),
        ("Who was Player of the Match?", "yet"),
    ]:
        reply, _, eligible = answer(s, question, [e])
        assert not eligible and word in reply, (question, reply)
