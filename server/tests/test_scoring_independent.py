"""Hand-scored T20 fixtures. Expected figures never come from replaying the scorer."""

import pytest

from app.domain.cricket import advance, initial
from app.domain.intelligence import answer, commentary


def play(state, outcomes):
    events = []
    for outcome in outcomes:
        state, event = advance(state, outcome)
        events.append(event)
    return state, events


def test_scorebook_and_strike_at_every_delivery():
    # Two 19-run overs either side of a double-wicket maiden. The sixth
    # legal ball of each over tests a single, a wicket and a dot respectively.
    a, b, c, d = "S. Kale", "V. Anand", "D. Joshi", "P. Shah"
    # outcome, striker, team total, legal balls, free hit still pending
    ledger = [
        ("1", a, 1, 1, False),
        ("wd", b, 2, 1, False),
        ("nb4", b, 7, 1, True),
        ("wd", b, 8, 1, True),
        ("3", b, 11, 2, False),
        ("2", a, 13, 3, False),
        ("0", a, 13, 4, False),
        ("nb", a, 14, 4, True),
        ("4", a, 18, 5, False),
        ("1", a, 19, 6, False),
        ("0", a, 19, 7, False),
        ("0", a, 19, 8, False),
        ("W", a, 19, 9, False),
        ("0", c, 19, 10, False),
        ("0", c, 19, 11, False),
        ("W", c, 19, 12, False),
        ("6", b, 25, 13, False),
        ("2", b, 27, 14, False),
        ("1", b, 28, 15, False),
        ("wd", d, 29, 15, False),
        ("3", d, 32, 16, False),
        ("nb4", b, 37, 16, True),
        ("1", b, 38, 17, False),
        ("0", d, 38, 18, False),
    ]
    state, history = initial(), []
    previous = 0
    for outcome, striker, runs, balls, free in ledger:
        state, event = advance(state, outcome)
        history.append(event)
        assert event["striker"] == striker
        assert event["legal"] is (balls > previous)
        assert (event["over"], event["ballInOver"]) == (
            previous // 6 + 1,
            previous % 6 + 1,
        )
        assert event["score"] == {
            "runs": runs,
            "legalBalls": balls,
            "wickets": int(balls >= 9) + int(balls >= 12),
        }
        assert event["patch"]["freeHit"] is free
        assert event["complete"] is (balls > previous and balls in (6, 12, 18))
        if free:
            with pytest.raises(ValueError, match="free hit"):
                advance(state, "W")
        previous = balls

    card = state["cards"][0]
    assert card["active"] == [b, d]
    assert (card["wd"], card["nb"]) == (3, 3)
    assert card["overs"] == [19, 0, 19]
    assert card["falls"] == [[a, 19, 9], [c, 19, 12]]
    assert card["partnership"] == [19, 6]
    assert card["bat"] == {
        a: dict(r=8, b=9, four=1, six=0, out="b H. Reddy"),
        b: dict(r=21, b=7, four=2, six=1, out=None),
        c: dict(r=0, b=3, four=0, six=0, out="b H. Reddy"),
        d: dict(r=3, b=2, four=0, six=0, out=None),
    }
    assert card["bowl"] == {
        "S. Jain": dict(r=19, b=6, w=0),
        "H. Reddy": dict(r=0, b=6, w=2),
        "B. Kumar": dict(r=19, b=6, w=0),
    }
    assert [e["bowler"] for e in history if e["complete"] and not e["overRuns"]] == [
        "H. Reddy"
    ]
    assert "12.67" in answer(state, "Current run rate?", history)[0]
    assert "19 runs in 6 legal balls" in answer(state, "Partnership?", history)[0]
    assert "19/2" in commentary(history[15], history[:15])[0]


@pytest.mark.parametrize(
    "first, second, chase_score, result",
    [
        (["W"] * 10, ["wd"], (1, 0, 0), "Bengaluru Bolts won by 10 wicket(s)"),
        (
            ["4"] + ["0"] * 119,
            ["nb4"],
            (5, 0, 0),
            "Bengaluru Bolts won by 10 wicket(s)",
        ),
        (["W"] * 10, ["W"] * 10, (0, 10, 10), "Match tied"),
        (["1"] * 120, ["1"] * 120, (120, 0, 120), "Match tied"),
        (
            ["6"] + ["W"] * 10,
            ["4"] + ["W"] * 10,
            (4, 10, 11),
            "Mumbai Waves won by 2 run(s)",
        ),
        (
            ["1"] * 120,
            ["1"] * 119 + ["0"],
            (119, 0, 120),
            "Mumbai Waves won by 1 run(s)",
        ),
        (
            ["1"] * 120,
            ["W"] + ["1"] * 118 + ["6"],
            (124, 1, 120),
            "Bengaluru Bolts won by 9 wicket(s)",
        ),
    ],
)
def test_finish_and_loop(first, second, chase_score, result):
    state, events = play(initial(), first)
    assert not any(e["ended"] for e in events[:-1])
    assert events[-1]["ended"] and events[-1]["window"] == {"innings": 2, "over": 1}
    assert state["result"] is None and len(state["cards"]) == 1
    final, chase = play(state, second)
    assert final["cards"][0] == state["cards"][0]
    assert not any(e["ended"] or e["result"] for e in chase[:-1])
    assert chase[-1]["ended"] and chase[-1]["window"] is None
    assert final["result"] == chase[-1]["result"] == result
    assert (
        tuple(chase[-1]["score"][k] for k in ("runs", "wickets", "legalBalls"))
        == chase_score
    )
    assert result in answer(final, "Who won?", events + chase)[0]
    fresh, opening = advance(final, "1")
    assert fresh["cycle"] == 2 and fresh["result"] is None
    assert len(fresh["cards"]) == 1 and opening["striker"] == "S. Kale"
    assert opening["score"] == dict(runs=1, wickets=0, legalBalls=1)
    assert opening["window"] == dict(innings=1, over=2)


def test_chase_equation_uses_legal_balls_and_respects_innings():
    # 121 to win. One wide, one no-ball and five singles leave 114 off 115.
    state, events = play(initial(), ["1"] * 120 + ["wd", "nb"] + ["1"] * 5)
    chase = answer(state, "Required rate?", events)[0]
    for phrase in (
        "Target 121",
        "114 from 115",
        "Required rate 5.95",
        "current rate 8.40",
    ):
        assert phrase in chase
    assert "120/0 in 20.0" in answer(state, "First innings score?", events)[0]
    assert "7/0 in 0.5" in answer(state, "Score?", events)[0]
