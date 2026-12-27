"""Verified Telugu and romanized aliases for official catalogue dishes.

Aliases resolve a user phrase to a requested dish label. They do not add
dishes to the catalogue. Ambiguous phrases must be clarified instead of
being mapped to one dish.
"""

from __future__ import annotations

import re

# Request labels that users ask for even when the catalogue lists only a
# related or regional variant. These labels are not catalogue dishes.
REQUEST_LABELS = frozenset(
    {
        "chicken biryani",
        "paneer tikka",
        "fish curry",
    }
)

# Telugu script and romanized forms for each official catalogue base name.
CATALOGUE_ALIASES: dict[str, tuple[str, ...]] = {
    "Aloo Paratha": (
        "ఆలూ పరాఠా",
        "అలూ పరాఠా",
        "ఆలు పరాఠా",
        "ఆలూ పరోటా",
        "aloo parota",
        "alu paratha",
        "alu parota",
        "aloo paratha",
    ),
    "Bhel Puri": ("భేల్ పూరీ", "భేల్ పురి", "bhel puri"),
    "Butter Chicken": ("బటర్ చికెన్", "butter chicken"),
    "Chettinad Chicken": ("చెట్టినాడ్ చికెన్", "chettinad chicken"),
    "Chicken Kathi Roll": ("చికెన్ కఠి రోల్", "చికెన్ కతి రోల్", "chicken kathi roll"),
    "Chilli Paneer": ("చిల్లీ పనీర్", "చిల్లి పనీర్", "chilli paneer"),
    "Chocolate Brownie": ("చాక్లెట్ బ్రౌనీ", "chocolate brownie"),
    "Chole Bhature": ("ఛోలే భటూరే", "చోలే భటూరే", "chole bhature"),
    "Crab Masala": ("క్రాబ్ మసాలా", "crab masala"),
    "Dabeli": ("దాబేలి", "డాబేలి", "dabeli"),
    "Dal Makhani": ("దాల్ మఖనీ", "దాల్ మఖ్నీ", "dal makhani"),
    "Egg Biryani": ("ఎగ్ బిర్యానీ", "ఎగ్ బిర్యాని", "egg biriyani"),
    "Egg Fried Rice": ("ఎగ్ ఫ్రైడ్ రైస్", "egg fried rice"),
    "Fish Fry": ("ఫిష్ ఫ్రై", "fish fry"),
    "Fruit Custard": ("ఫ్రూట్ కస్టర్డ్", "fruit custard"),
    "Grilled Chicken Bowl": ("గ్రిల్డ్ చికెన్ బౌల్", "grilled chicken bowl"),
    "Gulab Jamun": (
        "గులాబ్ జామున్",
        "గులాబ్ జామూన్",
        "గులాబ్ జామును",
        "gulab jamun",
        "gulab jamoon",
        "gulaab jamun",
    ),
    "Hyderabadi Chicken Biryani": (
        "హైదరాబాదీ చికెన్ బిర్యానీ",
        "హైదరాబాదీ చికెన్ బిర్యాని",
        "హైదరాబాద్ చికెన్ బిర్యానీ",
        "hyderabadi chicken biryani",
        "hyderabadi chicken biriyani",
    ),
    "Idli Sambar": ("ఇడ్లీ సాంబార్", "ఇడ్లి సాంబార్", "idli sambar"),
    "Jeera Rice": ("జీరా రైస్", "jeera rice"),
    "Kadai Paneer": ("కడాయి పనీర్", "కఢాయి పనీర్", "kadai paneer"),
    "Kung Pao Chicken": ("కుంగ్ పావో చికెన్", "kung pao chicken"),
    "Lemon Rice": ("లెమన్ రైస్", "lemon rice"),
    "Masala Dosa": ("మసాలా దోశ", "మసాలా దోసె", "masala dosa", "masala dosai"),
    "Medu Vada": ("మెదు వడ", "మెదు వడా", "medu vada"),
    "Millet Khichdi": ("మిల్లెట్ ఖిచ్డీ", "millet khichdi"),
    "Mutton Biryani": ("మటన్ బిర్యానీ", "మటన్ బిర్యాని", "mutton biriyani"),
    "Mysore Masala Dosa": ("మైసూర్ మసాలా దోశ", "మైసూరు మసాలా దోశ", "mysore masala dosa"),
    "Paneer Biryani": ("పనీర్ బిర్యానీ", "పనీర్ బిర్యాని", "paneer biriyani"),
    "Paneer Butter Masala": ("పనీర్ బటర్ మసాలా", "paneer butter masala"),
    "Paneer Tikka Salad": (
        "పనీర్ టిక్కా సలాడ్",
        "పనీర్ టిక్కా సాలడ్",
        "paneer tikka salad",
    ),
    "Pani Puri": ("పానీ పూరీ", "పానీపూరి", "pani puri"),
    "Pav Bhaji": ("పావ్ భాజీ", "పావ్ భాజి", "pav bhaji"),
    "Peanut Chikki": ("పీనట్ చిక్కీ", "peanut chikki"),
    "Prawn Curry": ("ప్రాన్ కర్రీ", "రొయ్యల కర్రీ", "prawn curry"),
    "Quinoa Salad": ("క్వినోవా సలాడ్", "quinoa salad"),
    "Rasmalai": ("రసమలై", "రస్‌మలై", "rasmalai"),
    "Rava Upma": ("రవ్వ ఉప్మా", "రవా ఉప్మా", "rava upma"),
    "Rogan Josh": ("రోగన్ జోష్", "rogan josh"),
    "Schezwan Fried Rice": ("షెజ్వాన్ ఫ్రైడ్ రైస్", "schezwan fried rice"),
    "Sprouts Chaat": ("స్ప్రౌట్స్ చాట్", "sprouts chaat"),
    "Vada Pav": ("వడ పావ్", "వడాపావ్", "vada pav"),
    "Veg Dum Biryani": ("వెజ్ దమ్ బిర్యానీ", "veg dum biryani"),
    "Veg Hakka Noodles": ("వెజ్ హక్కా నూడుల్స్", "veg hakka noodles"),
    "Veg Manchurian": ("వెజ్ మంచూరియన్", "veg manchurian"),
    "Veg Thali": ("వెజ్ థాలీ", "వెజ్ తాలీ", "veg thali"),
}

# Phrases that identify a requested dish even when that exact name is absent.
REQUEST_ALIASES: dict[str, tuple[str, ...]] = {
    "chicken biryani": (
        "చికెన్ బిర్యానీ",
        "చికెన్ బిర్యాని",
        "కోడి బిర్యానీ",
        "కోడి బిర్యాని",
        "kodi biryani",
        "kodi biriyani",
        "chicken biriyani",
        "chicken biryani",
    ),
    "paneer tikka": ("పనీర్ టిక్కా", "paneer tikka"),
    "fish curry": (
        "ఫిష్ కర్రీ",
        "ఫిష్ కరీ",
        "చేపల కర్రీ",
        "చేపల పులుసు",
        "fish curry",
        "chepala curry",
        "chapala curry",
    ),
}

# These phrases can refer to more than one catalogue dish.
AMBIGUOUS_ALIASES: tuple[str, ...] = (
    "టిక్కా",
    "tikka",
    "పనీర్",
    "paneer",
    "కర్రీ",
    "curry",
)

_ASCII_ALIAS = re.compile(r"^[a-z0-9][a-z0-9 ]*[a-z0-9]$|^[a-z0-9]$")


def _alias_pairs() -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for target, aliases in CATALOGUE_ALIASES.items():
        english = target.lower()
        for alias in aliases:
            pairs.append((alias, english))
    for target, aliases in REQUEST_ALIASES.items():
        for alias in aliases:
            pairs.append((alias, target))
    return tuple(pairs)


DISH_ALIASES: tuple[tuple[str, str], ...] = _alias_pairs()
_SORTED_DISH_ALIASES: tuple[tuple[str, str], ...] = tuple(
    sorted(DISH_ALIASES, key=lambda item: len(item[0]), reverse=True)
)
_ALIAS_PATTERNS: dict[str, re.Pattern[str]] = {}


def apply_dish_aliases(text: str) -> str:
    """Replace verified aliases with the English dish phrase they denote."""
    cleaned = text if isinstance(text, str) else ""
    for source, target in _SORTED_DISH_ALIASES:
        cleaned = _replace_alias(cleaned, source, target)
    return cleaned


def ambiguous_alias(text: str) -> bool:
    """True when the message uses a short alias with more than one meaning."""
    lowered = text.lower()
    resolved = apply_dish_aliases(text).lower()
    for alias in AMBIGUOUS_ALIASES:
        if alias in text or alias in lowered:
            if _longer_alias_resolved(alias, resolved):
                continue
            return True
    return False


def alias_targets() -> set[str]:
    """Return every English label an alias may resolve to."""
    return {target.lower() for target in CATALOGUE_ALIASES} | set(REQUEST_LABELS)


def _longer_alias_resolved(alias: str, resolved: str) -> bool:
    if alias in {"పనీర్", "paneer"} and "paneer " in resolved:
        return True
    if alias in {"టిక్కా", "tikka"} and "tikka " in f"{resolved} ":
        return "paneer tikka" in resolved
    if alias in {"కర్రీ", "curry"} and "curry" in resolved:
        return any(label in resolved for label in ("fish curry", "prawn curry"))
    return False


def _replace_alias(text: str, source: str, target: str) -> str:
    if not source:
        return text
    if source.isascii() and _ASCII_ALIAS.fullmatch(source.lower()):
        pattern = _ALIAS_PATTERNS.get(source)
        if pattern is None:
            pattern = re.compile(
                rf"(?<![A-Za-z0-9]){re.escape(source)}(?![A-Za-z0-9])",
                re.IGNORECASE,
            )
            _ALIAS_PATTERNS[source] = pattern
        return pattern.sub(f" {target} ", text)
    return text.replace(source, f" {target} ")
