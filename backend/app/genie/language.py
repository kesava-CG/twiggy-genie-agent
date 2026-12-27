"""Per-turn reply language and exact display-name preservation."""

from __future__ import annotations

import re

_TELUGU = re.compile(r"[\u0C00-\u0C7F]")
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
_LATIN_LETTER = re.compile(r"[A-Za-z]")
_LATIN_NAME = re.compile(r"^[A-Za-z][A-Za-z .'-]{0,79}$")
_TOKEN = re.compile(r"[A-Za-z]+")
_ENGLISH_HINTS = frozenset(
    {
        "i",
        "want",
        "the",
        "a",
        "an",
        "please",
        "show",
        "my",
        "cart",
        "order",
        "find",
        "what",
        "would",
        "like",
        "just",
        "one",
        "portion",
        "hello",
        "hi",
        "yes",
        "no",
        "thanks",
        "thank",
        "preview",
        "place",
        "how",
        "many",
        "which",
        "restaurant",
        "menu",
        "available",
    }
)
_ROMAN_TELUGU = frozenset(
    {
        "naku",
        "naaku",
        "naakuu",
        "kavali",
        "kaavali",
        "kaavaali",
        "undi",
        "unnadi",
        "cheyyi",
        "chey",
        "cheyandi",
        "cheyyandi",
        "cheyyava",
        "chestava",
        "cheyyali",
        "emi",
        "emiti",
        "entha",
        "ikkada",
        "ippudu",
        "tinali",
        "tinalani",
        "ivvandi",
        "cheppandi",
        "enduku",
        "ela",
        "ekkada",
        "meeru",
        "nenu",
        "manaki",
        "maaku",
        "oka",
        "okati",
        "rendu",
        "chalu",
        "chaalu",
        "sare",
        "avunu",
        "vaddu",
        "cheyava",
        "pampandi",
        "ivvu",
    }
)

# Independent vowels and consonants for a conservative Latin-to-Telugu restore.
_VOWELS = {
    "aa": "ా",
    "ee": "ీ",
    "ii": "ీ",
    "oo": "ో",
    "uu": "ూ",
    "ai": "ై",
    "au": "ౌ",
    "a": "",
    "e": "ె",
    "i": "ి",
    "o": "ొ",
    "u": "ు",
}
_INDEPENDENT = {
    "aa": "ఆ",
    "ee": "ఈ",
    "ii": "ఈ",
    "oo": "ఓ",
    "uu": "ఊ",
    "ai": "ఐ",
    "au": "ఔ",
    "a": "అ",
    "e": "ఎ",
    "i": "ఇ",
    "o": "ఒ",
    "u": "ఉ",
}
_CONSONANTS = {
    "bh": "భ",
    "ch": "చ",
    "dh": "ధ",
    "gh": "ఘ",
    "jh": "ఝ",
    "kh": "ఖ",
    "ph": "ఫ",
    "sh": "శ",
    "th": "థ",
    "b": "బ",
    "c": "క",
    "d": "ద",
    "f": "ఫ",
    "g": "గ",
    "h": "హ",
    "j": "జ",
    "k": "క",
    "l": "ల",
    "m": "మ",
    "n": "న",
    "p": "ప",
    "q": "క",
    "r": "ర",
    "s": "స",
    "t": "త",
    "v": "వ",
    "w": "వ",
    "x": "క్స",
    "y": "య",
    "z": "జ",
}


def has_telugu_script(text: str) -> bool:
    return isinstance(text, str) and _TELUGU.search(text) is not None


def has_romanized_telugu(text: str) -> bool:
    """True when the current turn uses common romanized Telugu words."""
    return isinstance(text, str) and _romanized_telugu(text)


def is_code_mixed(text: str) -> bool:
    """True when the current turn contains both Telugu script and Latin words."""
    return has_telugu_script(text) and _LATIN_WORD.search(text) is not None


def reply_style(message: str, language_code: str | None = None) -> str:
    """Classify the current turn as english, telugu, or mixed."""
    text = message if isinstance(message, str) else ""
    language = resolve_turn_language(text, language_code)
    if language != "te-IN":
        return "english"
    if is_code_mixed(text):
        return "mixed"
    return "telugu"


def resolve_turn_language(message: str, language_code: str | None = None) -> str:
    """Choose the reply language from the current turn only."""
    text = message if isinstance(message, str) else ""
    if has_telugu_script(text) or _romanized_telugu(text):
        return "te-IN"
    if _clearly_english(text):
        return "en-IN"
    if language_code == "te-IN":
        return "te-IN"
    if language_code == "en-IN":
        return "en-IN"
    return "en-IN"


def reply_speech_language(reply: str, requested: str | None = None) -> str:
    """Speak the displayed reply in the language it actually uses."""
    text = reply if isinstance(reply, str) else ""
    telugu_chars = len(_TELUGU.findall(text))
    latin_chars = len(_LATIN_LETTER.findall(text))
    if telugu_chars and latin_chars:
        # Dish and restaurant names stay in English, so a Telugu sentence can
        # still contain more Latin letters than Telugu characters.
        telugu_share = telugu_chars / (telugu_chars + latin_chars)
        if telugu_chars >= 8 or telugu_share >= 0.28:
            return "te-IN"
        return "en-IN"
    if telugu_chars:
        return "te-IN"
    if latin_chars:
        return "en-IN"
    if requested in {"te-IN", "en-IN"} and not text.strip():
        return requested
    return "en-IN"


def _tokens(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN.findall(text)}


def _romanized_telugu(text: str) -> bool:
    return bool(_tokens(text) & _ROMAN_TELUGU)


def _clearly_english(text: str) -> bool:
    if not isinstance(text, str) or has_telugu_script(text) or _romanized_telugu(text):
        return False
    tokens = _tokens(text)
    if not tokens:
        return False
    return bool(tokens & _ENGLISH_HINTS)


def restore_display_name(reply: str, display_name: str | None) -> str:
    """Keep the registered Latin display_name instead of a transliteration."""
    if not isinstance(reply, str) or not display_name:
        return reply
    restored = re.sub(re.escape(display_name), display_name, reply, flags=re.IGNORECASE)
    for variant in _telugu_name_variants(display_name):
        if variant and variant in restored:
            restored = restored.replace(variant, display_name)
    return restored


def _telugu_name_variants(display_name: str) -> set[str]:
    if not _LATIN_NAME.fullmatch(display_name):
        return set()
    bases = {display_name}
    lowered = display_name.lower()
    if lowered.startswith("bh"):
        bases.add("b" + display_name[2:])
    elif lowered.startswith("b"):
        bases.add("bh" + display_name[1:])
    variants: set[str] = set()
    for base in bases:
        variants.add(_transliterate_latin_name(base, long_a=False))
        variants.add(_transliterate_latin_name(base, long_a=True))
    return {item for item in variants if item}


def _transliterate_latin_name(display_name: str, *, long_a: bool) -> str:
    text = re.sub(r"[^a-z]", "", display_name.lower())
    if not text:
        return ""
    vowels = dict(_VOWELS)
    independent = dict(_INDEPENDENT)
    if long_a:
        vowels["a"] = "ా"
        independent["a"] = "ఆ"
    parts: list[str] = []
    index = 0
    at_start = True
    while index < len(text):
        vowel = _match_token(text, index, vowels)
        if vowel is not None and at_start:
            parts.append(independent[vowel])
            index += len(vowel)
            at_start = False
            continue
        consonant = _match_token(text, index, _CONSONANTS)
        if consonant is None:
            index += 1
            continue
        index += len(consonant)
        glyph = _CONSONANTS[consonant]
        vowel = _match_token(text, index, vowels)
        if vowel is None:
            parts.append(glyph + "్")
        else:
            parts.append(glyph + vowels[vowel])
            index += len(vowel)
        at_start = False
    return "".join(parts)


def _match_token(text: str, index: int, table: dict[str, str]) -> str | None:
    for size in (2, 1):
        token = text[index : index + size]
        if token in table:
            return token
    return None
