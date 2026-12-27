"""Permanent team and batting-position IDs. A toss freezes a match roster."""

TEAMS = ["Mumbai Waves", "Bengaluru Bulls"]
PLAYERS = [
    [
        "S. Kale",
        "V. Anand",
        "D. Joshi",
        "P. Shah",
        "N. Dubey",
        "A. Deshmukh",
        "K. Patel",
        "R. Khan",
        "M. Ali",
        "S. Kulkarni",
        "T. Bose",
    ],
    [
        "N. Rao",
        "D. Singh",
        "V. Das",
        "S. Iyer",
        "A. Sharma",
        "R. Mehta",
        "S. Jain",
        "H. Reddy",
        "B. Kumar",
        "F. Ahmed",
        "G. Nair",
    ],
]


# Zero-based batting positions. Seam at the start and finish, spin in the middle.
ROTATION = (8, 10, 8, 10, 6, 5, 7, 9, 7, 9, 5, 7, 9, 7, 6, 9, 8, 10, 8, 10)
STYLES = (
    "Right-arm medium",
    "Right-arm fast-medium",
    "Leg spin",
    "Right-arm fast",
    "Left-arm orthodox",
    "Left-arm fast",
)
ROLES = ["Batter"] * 4 + ["Wicketkeeper-batter"] + ["All-rounder"] * 2 + ["Bowler"] * 4


def roster(team):
    return [
        dict(
            id=f"{team}:{i + 1}",
            name=name,
            position=i + 1,
            role=ROLES[i],
            captain=i == (1 if team == 1 else 2),
            vice=i == (5 if team == 1 else 0),
            keeper=i == 4,
            hand="Left" if i in ((1, 4, 9) if team == 1 else (0, 5, 8)) else "Right",
            style=STYLES[i - 5] if i >= 5 else None,
            eligible=i >= 5,
            batting=[88, 91, 89, 86, 83, 78, 72, 54, 42, 38, 28][i],
            bowling=[0, 0, 0, 0, 0, 71, 78, 85, 92, 86, 90][i],
        )
        for i, name in enumerate(PLAYERS[team - 1])
    ]


def toss(cycle, stamp, first_ball, rng):
    winner = rng.choice((1, 2))
    decision = rng.choice(("bat", "bowl"))
    first = winner if decision == "bat" else 3 - winner
    return dict(
        cycle=cycle,
        winner=TEAMS[winner - 1],
        decision=decision,
        first=first,
        order=[TEAMS[first - 1], TEAMS[2 - first]],
        teams=[dict(id=i, name=TEAMS[i - 1], xi=roster(i)) for i in (1, 2)],
        openers=PLAYERS[first - 1][:2],
        opener=PLAYERS[2 - first][ROTATION[0]],
        startedAt=stamp.isoformat(),
        firstBallAt=first_ball.isoformat(),
    )


def award(cards):
    # One performance score per player, including shared run-out credits.
    scores = {}
    for c in cards:
        for name, p in c["bat"].items():
            scores[name] = scores.get(name, 0) + p["r"]
        for name, p in c["bowl"].items():
            scores[name] = scores.get(name, 0) + 25 * p["w"] + 6 * p["m"]
        for out in c["dismissals"]:
            for name in out["fielders"]:
                scores[name] = scores.get(name, 0) + 10 // len(out["fielders"])
    return min(scores, key=lambda name: (-scores[name], name))
