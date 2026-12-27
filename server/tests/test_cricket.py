import random

import pytest
from app.domain.cricket import advance, initial, window


def series(outcomes):
    s = initial()
    for x in outcomes:
        s, event = advance(s, x)
    return s, event


def test_rotation():
    s, b = series(["0", "1", "4", "wd", "nb4", "wd"])
    c = s["cards"][0]
    assert c["runs"] == 12 and c["legalBalls"] == 3 and c["freeHit"]
    assert c["bat"]["V. Anand"]["b"] == 2
    with pytest.raises(ValueError):
        advance(s, "W")
    s, b = advance(s, "0")
    s, b = advance(s, "W")
    assert len(s["cards"][0]["falls"]) == 1
    s, b = advance(s, "1")
    assert b["complete"] and b["striker"] == s["cards"][0]["active"][0]
    assert window(s) == {"innings": 1, "over": 2}


def test_finish():
    s, b = series(["0"] * 120)
    assert window(s) == {"innings": 2, "over": 1}
    s, b = advance(s, "wd")
    assert s["result"] and b["score"]["legalBalls"] == 0
    s, b = advance(s, "4")
    assert s["cycle"] == 2 and b["innings"] == 1
    assert series(["W"] * 20)[0]["result"] == "Match tied"


def test_totals():
    rng = random.Random(1)
    from app.domain.cricket import draw

    s = initial()
    for _ in range(1000):
        s, b = advance(s, draw(s, rng))
        c = s["cards"][-1]
        assert (
            sum(p["r"] for p in c["bat"].values()) + c["wd"] + c["nb"]
            == sum(c["overs"])
            == c["runs"]
        )
        assert sum(p["r"] for p in c["bowl"].values()) == c["runs"]
        assert sum(p["b"] for p in c["bat"].values()) == c["legalBalls"] + c["nb"]
        assert max(p["b"] for p in c["bowl"].values()) <= 24
        assert sum(p["w"] for p in c["bowl"].values()) == c["wickets"]
