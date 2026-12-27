"""Normalize fan shorthand and resolve the innings before fetching history."""

import re
from unicodedata import normalize


_ALIASES = {
    "rn": "now",
    "atm": "now",
    "wkts": "wickets",
    "wkt": "wicket",
    "ovs": "overs",
    "sr": "strike rate",
    "econ": "economy",
    "rr": "run rate",
    "req": "required",
    "reqd": "required",
    "requried": "required",
    "requird": "required",
    "remaing": "remaining",
    "remaning": "remaining",
    "scoer": "score",
    "scorrer": "scorer",
    "wckts": "wickets",
    "boundries": "boundaries",
    "4s": "fours",
    "6s": "sixes",
    "4's": "fours",
    "6's": "sixes",
    "kitna score hai": "score",
    "score kya hai": "score",
    "score kitna hai": "score",
    "kitne run chahiye": "runs required",
    "kitne runs chahiye": "runs required",
    "kitne chahiye": "runs required",
    "kitna chahiye": "runs required",
    "kitne wicket gire": "wickets",
    "kitne wickets gire": "wickets",
    "kitni balls bachi hai": "balls left",
    "kaun batting kar raha hai": "who is batting",
    "non striker": "non-striker",
    "runrate": "run rate",
    "strikerate": "strike rate",
    "who's in": "who's batting",
    "who's out there": "who's batting",
    "how's it going": "match situation",
    "catch me up": "recap",
    "what did i miss": "recap",
    "what's going on": "match situation",
    "what's the equation": "chase",
    "how many more to win": "runs to win",
    "how's the chase going": "how is the chase",
    "asking rate": "required rate",
    "how many to win": "runs to win",
    "runs to get": "runs required",
    "what's the ask": "required rate",
    "how's the game going": "match situation",
    "how's the match going": "match situation",
    "where are we at": "match situation",
    "how are we looking": "match situation",
    "what's happening": "match situation",
    "how's the chase looking": "how is the chase",
    "how much to get": "runs to win",
    "who's at the crease": "current batters",
    "who's facing": "on strike",
    "who got out": "last wicket",
    "who fell last": "last wicket",
    "in the hut": "down",
    "how many down": "how many wickets down",
    "stand": "partnership",
    "top run getter": "top scorer",
    "1st innings": "first innings",
    "2nd innings": "second innings",
    "innings 1": "first innings",
    "innings 2": "second innings",
    "1st inns": "first innings",
    "2nd inns": "second innings",
    "first inns": "first innings",
    "second inns": "second innings",
}
_SHORTHAND = re.compile(r"\b(?:" + "|".join(map(re.escape, _ALIASES)) + r")\b")
_INNINGS = re.compile(
    r"\b(?:in |of |for )?(?:the )?(first|second|previous|this|current) innings\b"
)

# Match complete fan questions only. A mixed-language qualifier or instruction
# must never disappear while translating an otherwise supported question.
_FAN_QUESTIONS = {
    "स्कोर क्या है": "score",
    "स्कोर कितना है": "score",
    "सबसे ज्यादा रन किसने बनाए": "top scorer",
    "टॉप स्कोरर कौन है": "top scorer",
    "top scorer kaun hai": "top scorer",
    "sabse zyada run kisne banaye": "top scorer",
    "कौन बल्लेबाजी कर रहा है": "who is batting",
    "अभी कौन बल्लेबाजी कर रहा है": "who is batting",
    "abhi kaun batting kar raha hai": "who is batting",
    "स्ट्राइक पर कौन है": "on strike",
    "strike pe kaun hai": "on strike",
    "strike par kaun hai": "on strike",
    "कितनी गेंदें बची हैं": "balls left",
    "kitni balls bachi hain": "balls left",
    "कितने रन चाहिए": "runs required",
    "जीतने के लिए कितने रन चाहिए": "runs required",
    "जरूरी रन रेट क्या है": "required rate",
    "required run rate kya hai": "required rate",
    "सबसे ज्यादा विकेट किसने लिए": "most wickets",
    "sabse zyada wickets kisne liye": "most wickets",
    "कितनी बाउंड्री लगी हैं": "boundaries",
    "kitni boundaries lagi": "boundaries",
    "पिछले दो ओवर में क्या हुआ": "last two overs",
    "last do overs mein kya hua": "last two overs",
    "what about the previous innings": "previous innings score",
    "what about previous innings": "previous innings score",
    "पिछली पारी का स्कोर क्या था": "previous innings score",
    "pichli innings ka score kya tha": "previous innings score",
    "साझेदारी कितने रन की है": "partnership",
    "partnership kitne runs ki hai": "partnership",
    "किस ओवर में सबसे ज्यादा रन बने": "highest scoring over",
    "kis over mein sabse zyada run bane": "highest scoring over",
    "और उसका स्ट्राइक रेट": "and his strike rate",
    "uska strike rate kya hai": "his strike rate",
}


def normalize_question(text):
    text = normalize("NFKC", text).casefold().replace("’", "'")
    text = " ".join(text.replace(",", " ").strip(" ?.!।").split())
    text = re.sub(r"\b(what|who|how)s\b", r"\1's", text)
    text = re.sub(r"^(?:(?:hey|hi|yo|bro|mate|bhai|please|pls|plz) )+", "", text)
    text = re.sub(r" (?:bro|mate|bhai|please|pls|plz)$", "", text)
    # Accept Hindi spellings with or without the nukta (ज्यादा / ज़्यादा).
    translated = _FAN_QUESTIONS.get(text.replace("\u093c", ""))
    if translated:
        return translated
    return _SHORTHAND.sub(lambda m: _ALIASES[m[0]], text)


def requested_innings(q, current):
    references = set(_INNINGS.findall(q))
    numbers = {
        "first": 1,
        "second": 2,
        "previous": current - 1,
        "this": current,
        "current": current,
    }
    selected = {numbers[ref] for ref in references}
    return next(iter(selected), current) if len(selected) <= 1 else 0


def without_innings(q):
    return " ".join(_INNINGS.sub(" ", q).split())


_INTENTS = {
    "top scorer": re.compile(
        r"(?:(?:who(?:'s| is| was)|what(?:'s| is| was)|show me|tell me) )?(?:the )?"
        r"(?:(?:top|leading|highest|best)(?: run)? scorer|(?:top|leading) batter|highest score|top score)"
        r"|(?:who|which batter) (?:has )?(?:scored |made )(?:the )?most(?: runs)?"
        r"|(?:who|which batter) has (?:the )?most runs|most runs"
    ),
    "score": re.compile(
        r"(?:(?:what(?:'s| is| was)|show me|tell me) )?(?:the )?(?:current |live )?(?:score|scorecard|total)"
    ),
    "who is batting": re.compile(r"who(?:'s| is) (?:currently )?batting"),
    "most wickets": re.compile(
        r"(?:(?:who|which bowler) (?:has |took |has taken |got |has got )?(?:the )?)?most wickets"
        r"|(?:(?:who is|who's) (?:the )?)?(?:leading|top) wicket[- ]taker"
    ),
    "boundaries": re.compile(
        r"(?:how many )?(?:total )?boundaries(?: (?:have been |were )?(?:hit|scored))?"
    ),
    "current partnership": re.compile(
        r"how many runs (?:did the (?:current )?partnership (?:contribute|add)"
        r"|has the (?:current )?partnership (?:contributed|added))"
    ),
    "highest scoring over": re.compile(
        r"(?:which|what) over (?:produced|yielded|had|saw) (?:the )?most runs"
    ),
    "recap": re.compile(
        r"(?:match )?(?:summary|recap|update|situation)|summari[sz]e the match"
    ),
    "run rate": re.compile(
        r"(?:(?:what(?:'s| is) )?(?:the )?(?:current )?(?:run|scoring) rate|crr)"
    ),
    "dots": re.compile(r"(?:how many )?(?:dot balls|dots)"),
    "wickets": re.compile(
        r"(?:how many )?wickets(?: (?:lost|down|fallen|have fallen))?"
    ),
}


def public_intent(q):
    """Only complete, context-free expressions may share computed facts."""
    text = re.sub(r" (?:so far|right now|now)$", "", without_innings(q))
    return next(
        (key for key, pattern in _INTENTS.items() if pattern.fullmatch(text)), None
    )


def needs_history(q):
    # Wicket falls and totals for multiple completed overs are on the card.
    q = without_innings(q)
    if re.search(r"\b(?:if|suppose|hypothetically)\b", q):
        return False
    return bool(
        re.search(
            r"\b(?:(?:last|previous|latest|recent) (?:\w+ )?(?:balls?|deliver(?:y|ies))"
            r"|(?:last|previous|past) (?:(?:1|one) )?(?:completed )?overs?"
            r"|(?:ball|delivery|at) \d{1,2}\.[1-6]|over \d{1,2}|(?:this|current) over|dots?)\b",
            q,
        )
    )


# The parser used to act on a single keyword in otherwise unrelated questions.
# Restrict even the deterministic path to cricket vocabulary and known names.
# No text from the question itself is ever forwarded for model phrasing.
_WORDS = frozenset(
    """
a about after all an and another are as at available ball balls batter batters batting
best better between both boundaries boundary bowled bowler bowlers bowling by can chase
compare completed conceded crease crr current delivered deliveries delivery did do does
dot dots down economy eight equation explain extra extras faced fallen faster figures
five for four fours free from get give going hand happened happens hard has have he
here higher highest him his hit hitting how hypothetically if in innings is it last
latest leading left legal live lose lost made many match me momentum more most much need
needed needs next nine no non notation now of off on one or out over overs pair
partnership past per please previous rate recap recent remain remaining required result
right rrr rule rules run runs scoring score scorecard scored scorer second seven show
single singles situation six sixes so far stats still strike striker summarise summarize
summary suppose take taken target team tell ten that the their them there they this
three to top total two us versus vs was were what when which who why wicket wickets
wide wides win winner winning won margin without yet s i just update doing pressure
looking tough numbers expensive falls along quick fast briefly currently gone against
playing chasing must taker
""".split()
)


def supported_vocabulary(q, card):
    if not q or not re.fullmatch(r"[a-z0-9 '.-]+", q):
        return False
    unknown = set(re.findall(r"[a-z]+", q)) - _WORDS
    if not unknown:
        return True
    for player in (*card["bat"], *card["bowl"]):
        unknown.difference_update(re.findall(r"[a-z]+", player.casefold()))
    return not unknown
