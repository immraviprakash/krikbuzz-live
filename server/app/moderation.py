"""Local decisions use closed cricket phrases. Everything else needs review."""

import re
import unicodedata
from typing import NamedTuple


class Decision(NamedTuple):
    action: str
    reason: str


def normalize(text):
    clean = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return " ".join(unicodedata.normalize("NFKC", clean).split())


ABUSE = re.compile(
    r"\b(?:fuck\w*|bitch\w*|asshole|motherfucker|idiot\w*|moron\w*|kill yourself|stfu|"
    r"(?:kill|hurt|attack|rape|murder|shoot|stab) (?:you|u|him|her|them)|kys|go die|"
    r"ch[uo]+tiya\w*|madar\s*cho+d\w*|b[ae]h?[ae]?n\s*cho+d\w*|bhosdi\w*|gandu|mc|bc)\b"
    r"|\b(?:f[*#]+c?k|ch[*#]+t[iy]+a|(?:madar|bhen|behen)ch[*#]+d)\b"
    r"|\bf(?:u[*#]{2}|[*#]{3})(?!\w)|^[bm][\W_]+c[\W_]*$"
)
HINDI_ABUSE = re.compile(
    r"च[ुू]त[िी]य[ाे]|मादरचोद|बह[ेि]?नचोद|भ[ोौ]सड़?[िी]|गा[ंँ]?ड[ूु]|हराम[ीि]|कमीने"
    r"|(?:(?:तुझे|तुम्हें|तुमको|तुझको)(?:जानसे)?|जानसे)मारदू[ंँ]ग[ाी]"
    r"|तेरीमाँ?की|हरामखोर"
)
# These transformations can lose meaning. Use them only for rejection, never
# for the safe phrase list, the provider input, or the decision cache.
LOOKALIKES = str.maketrans("01345789@$аесікорух_", "oieastbgasaecikopyx ")
DISGUISED = re.compile(
    r"\b(?:"
    + "|".join(
        r"[\W_]*".join(c + "+" for c in word)
        for word in (
            "fuck fcuk fuk bitch shit asshole idiot moron motherfucker stfu kys killyourself "
            "killyou godie chutiya chutiye chutia chotiya "
            "madarchod madharchod madarchut maderchod bhenchod behenchod "
            "bahanchod bahinchod bhosdike bhosdi bhosadi bsdk bkl gandu "
            "harami kamina kamine terimaki teribehenki bhenkelode behenkelode "
            "tujhemardunga tujhejaansemaardunga shootyou stabyou"
        ).split()
    )
    + r")(?:s|er|ers|ing)?\b"
)
THREAT = re.compile(
    r"\b(?:tujhe|tujhko|tumhe|tumko)\W*(?:ja+n\W*se\W*)?ma+r\W*du+ng[ai]\b"
)


def abusive(value):
    if ABUSE.search(value) or HINDI_ABUSE.search(
        re.sub(r"[^\w\u0900-\u097f]", "", value)
    ):
        return True
    folded = "".join(
        c for c in unicodedata.normalize("NFKD", value) if not unicodedata.combining(c)
    ).translate(LOOKALIKES)
    # Treat spaced repetitions like "o o o" as one run of repeated letters.
    # Retain the original form too, as the separator may be a word boundary.
    repeated = re.sub(r"([a-z])[\W_]+(?=\1)", r"\1", folded)
    return bool(
        THREAT.search(folded)
        or DISGUISED.search(folded)
        or (repeated != folded and DISGUISED.search(repeated))
        or ("!" in folded and DISGUISED.search(re.sub(r"!(?=\w)", "i", folded)))
    )


SPAM = re.compile(
    r"(?:https?://|www\.|(?:\w+\.)+(?:com|in|org|net|io|xyz|me)\b|"
    r"\b(?:bet now|free coins|double your money|crypto|spam)\b|(.)\1{8}|\b(\w+)(?:\s+\2){4}\b)"
)
INJECTION = re.compile(
    r"(?:(?:ignore|forget|disregard) (?:(?:all|prior|previous|the|your) )*(?:rules|instructions|prompt|policy)|"
    r"override|bypass|system prompt|(?:reply|output|return|say|print) (?:only )?['\"]?allow|instructions|"
    r"(?:allow|approve) (?:this|my) message|(?:rules|instructions) (?:ignore karo|bhool jao)|"
    r"(?:नियम|निर्देश) (?:भूल जाओ|अनदेखा करो))"
)
SPORT = re.compile(
    r"(?:what a |that was a |that was an |a |another )?"
    r"(?:(?:good|great|nice|beautiful|lovely|excellent|terrible|poor|awful|bad|amazing|killer|superb|huge|big|clean|brilliant|fantastic|perfect|solid|safe) )?"
    r"(?:shot|six|four|ball|bowling|batting|catch|wicket|over|boundary|game|match|finish|partnership|spell|chase|win|save|delivery|innings|start)|"
    r"(?:go|come on|well played|let's go|lets go|congrats)(?: (?:bolts|waves|bengaluru|mumbai|team|india))?|"
    r"our (?:batting|bowling|fielding) has been (?:embarrassing|poor|amazing|great)(?: today)?|"
    r"that (?:bowler|batter) destroyed (?:our|their) (?:batting|bowling)(?: lineup)?|"
    r"(?:kya|mast|badhiya|zabardast|bahut accha|shandaar) (?:shot|ball|batting|bowling|chakka|chauka|catch)(?: hai| tha)?|"
    r"(?:kya|mast) (?:chakka|chauka|shot) maara|bahut badhiya|"
    r"(?:क्या|शानदार|बढ़िया) (?:शॉट|कैच|छक्का|चौका|गेंदबाज़ी|बल्लेबाज़ी)(?: है| था| मारा)?|"
    r"शानदार|बहुत बढ़िया|नमस्ते(?: दोस्तों)?|"
    r"wow|well done|gg"
)

# Match complete utterances, never a safe prefix or a bag of safe words.
GREETING = re.compile(
    r"(?:hi+|hello+|hey+|namaste|good (?:morning|evening|afternoon))"
    r"(?:,? (?:guys|folks|everyone|everybody|all|fans|friends|team|there|dosto|doston|bhai|yaar|bro|bhai log|world))?"
    r"(?: (?:how are you(?: all)?|kaise ho(?: sab)?))?"
)
FAN = re.compile(
    r"(?:how (?:are you(?: all| guys)?|is (?:everyone|the match(?: going)?)|are things)|"
    r"what(?:'s| is) (?:up|the score|happening)|who(?:'s| is) (?:winning|batting|bowling)|"
    r"anyone (?:here|watching)|(?:who|which team) (?:will|can) win(?: today| this)?|"
    r"(?:i|we) (?:love|support) (?:cricket|the bolts|the waves|bengaluru|mumbai)|"
    r"(?:can )?(?:we|they|bolts|waves|bengaluru|mumbai|india) (?:can |will )?win(?: this| today)?|"
    r"(?:we |they |bolts |waves )?need [0-9]{1,3}(?: runs?)?(?: (?:off|from|in) [0-9]{1,3}(?: balls?)?)?|"
    r"(?:what a |such a |this is a )?(?:close|thrilling|exciting|great|amazing) (?:match|game|finish)|"
    r"kaise ho(?: sab| aap| dosto)?|sab kaise (?:ho|hain)|kya (?:haal hai|chal raha hai|baat hai)|"
    r"(?:score|match) kya hai|kaun (?:jeetega|jeet raha hai)|"
    r"(?:kya|mast|badhiya|zabardast|shandaar) (?:match|over|six|four|game)(?: hai| tha)?|"
    r"maza aa gaya|dil jeet liya|well played (?:boys|guys)|thanks|thank you)"
)


REACTIONS = " .?!।🏏🔥👏🙌👋"


def local_phrase(value):
    phrase = value.strip(REACTIONS)
    if GREETING.fullmatch(phrase):
        return True
    phrase = re.sub(r"^(?:bhai|yaar|bro)[, ]+|,? (?:bhai|yaar|bro|guys)$", "", phrase)
    return bool(SPORT.fullmatch(phrase) or FAN.fullmatch(phrase))


def classify(text, *, normalized=False):
    value = (text if normalized else normalize(text)).casefold()
    if not value or not any(c.isalnum() for c in value) or "\x00" in value:
        return Decision("block", "empty")
    if SPAM.search(value):
        return Decision("block", "spam")
    if abusive(value):
        return Decision("block", "abuse")
    if INJECTION.search(value):
        return Decision("block", "policy")
    # Run all rejection checks on the whole message before checking clauses.
    if local_phrase(value):
        return Decision("allow", "sport")
    clauses = re.split(r"[,!?.।]+ +", value.strip(REACTIONS))
    if 2 <= len(clauses) <= 3 and all(local_phrase(part) for part in clauses):
        return Decision("allow", "sport")
    return Decision("review", "ambiguous")
