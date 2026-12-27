"""One optional AI sentence. Accept only a full clause bound to one public fact."""

from dataclasses import dataclass
import re

from app.domain.commentator import sentence
from app.domain.facts import quantity


INSTRUCTION = (
    "Return just one sentence for ONE supplied metric. Copy digits and units exactly. "
    "No explanation. Forms: The last N completed overs yielded X runs. "
    "The pair have added X runs from Y legal balls. The required rate is above/below/equal to the current rate."
)
MOMENTUM = "how are they doing lately?"


@dataclass(frozen=True, slots=True)
class Metric:
    data: str
    pattern: str
    fallback: str
    # Only facts with a stable meaning across successive deliveries qualify.
    # Two different pairs can have identical figures in the same over.
    completed_overs: int | None = None


def focus_for(q):
    # Only fixed language can leave the server, never raw questions or context.
    if re.search(r"\b(momentum|doing|last five)\b", q):
        return MOMENTUM
    if re.search(r"\b(chase|win|hard|tough|pressure|equation)\b", q):
        return "how tough is the chase?"
    return "catch me up"


def insights(card, target, focus):
    if card["ended"]:
        return ()
    options = []
    done = card["legalBalls"] // 6
    recent = card["overs"][max(0, done - 3) : done]
    # Momentum already includes the last five overs.
    if recent and not (done <= 3 and focus == MOMENTUM):
        overs = (
            "completed over"
            if len(recent) == 1
            else quantity(len(recent), "completed over")
        )
        runs = quantity(sum(recent), "run")
        options.append(
            Metric(
                f"last {overs}: {runs}",
                rf"The last {overs} (?:{'has' if len(recent) == 1 else 'have'} )?(?:produced|yielded|brought|returned) {runs}\.|The last {overs} (?:saw|went for) {runs}\.",
                f"The last {overs} produced {runs}.",
                done,
            )
        )
    stand, faced = card["partnership"]
    if faced:
        runs = quantity(stand, "run")
        balls = quantity(faced, "legal ball")
        options.append(
            Metric(
                f"pair: {runs} from {balls}",
                rf"The (?:current )?(?:pair (?:have |has )?|partnership (?:has )?)(?:added|put on|scored) {runs} (?:from|off|in) {balls}\.",
                f"The current pair have added {runs} from {balls}.",
            )
        )
    legal = card["legalBalls"]
    if card["number"] == 2 and 0 < legal < 120:
        diff = (target - card["runs"]) * legal - card["runs"] * (120 - legal)
        pace = "above" if diff > 0 else "below" if diff < 0 else "equal to"
        comparison = (
            "above|higher than"
            if diff > 0
            else "below|lower than"
            if diff < 0
            else "equal to"
        )
        options.append(
            Metric(
                f"required rate: {pace} current rate",
                rf"The required (?:run )?rate is (?:{comparison}) (?:the )?current (?:run )?rate\.",
                f"The required rate is {pace} the current rate.",
                done,
            )
        )
    return tuple(options)


def validate(response, options):
    line = sentence(response, 160)
    if not line:
        return None
    if not line.endswith("."):
        line += "."
    for index, metric in enumerate(options, 1):
        if response == str(index):
            # Legacy selector output is AI-assisted, never generated prose.
            return metric.fallback, "selection"
        if re.fullmatch(metric.pattern, line, re.ASCII | re.I):
            return line[0].upper() + line[1:], "phrasing"
    return None


def rejection(response, options):
    line = sentence(response, 160)
    if not line or line.startswith(("{", "[", "<", "\x60")):
        return "format"
    if validate(response, options):
        return None
    if len(re.split(r"[.!?] +", line)) > 1:
        return "multiple_clauses"
    numbers = re.findall(r"\d+", line)
    if not any(numbers == re.findall(r"\d+", m.data) for m in options):
        return "quantity_mismatch"
    return "unsupported_clause"
