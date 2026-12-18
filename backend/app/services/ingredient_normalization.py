"""Recipe-agnostic ingredient text normalization, preparation extraction, and ambiguity handling.

All transformations run deterministically in local Python without any LLM or external API calls.
Unknown ingredients are always accepted and preserved verbatim alongside normalized forms.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_PAREN_GROUP_RE = re.compile(r"\(([^)]*)\)")
_DISJUNCTION_RE = re.compile(r"\s+(?:or|vs\.?|या)\s+|\s*/\s*", re.IGNORECASE)

# Safe spelling variations common across culinary & Indian-English inputs.
_SAFE_SPELLING_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bchillies\b", re.IGNORECASE), "chili"),
    (re.compile(r"\bchilli\b", re.IGNORECASE), "chili"),
    (re.compile(r"\bchillis\b", re.IGNORECASE), "chili"),
    (re.compile(r"\bchilies\b", re.IGNORECASE), "chili"),
    (re.compile(r"\byoghourt\b", re.IGNORECASE), "yogurt"),
    (re.compile(r"\byoghurt\b", re.IGNORECASE), "yogurt"),
    (re.compile(r"\btumeric\b", re.IGNORECASE), "turmeric"),
    (re.compile(r"\bcorriander\b", re.IGNORECASE), "coriander"),
    (re.compile(r"\bcinamon\b", re.IGNORECASE), "cinnamon"),
    (re.compile(r"\bcardamon\b", re.IGNORECASE), "cardamom"),
    (re.compile(r"\bfenugereek\b", re.IGNORECASE), "fenugreek"),
    (re.compile(r"\bgaram\s+masalla\b", re.IGNORECASE), "garam masala"),
    (re.compile(r"\bzeera\b", re.IGNORECASE), "jeera"),
)

# Standard general culinary Hindi/English lexical equivalents (optional enrichment, not a closed whitelist).
_GENERAL_CULINARY_EQUIVALENTS: dict[str, tuple[str, ...]] = {
    "Tomato": ("tomato", "tomatoes", "टमाटर", "tamatar"),
    "Potato": ("potato", "potatoes", "आलू", "aloo", "alu"),
    "Onion": ("onion", "onions", "प्याज", "प्याज़", "pyaz", "pyaaz"),
    "Garlic": ("garlic", "लहसुन", "lehsun", "lahsun"),
    "Ginger": ("ginger", "अदरक", "adrak"),
    "Green Chili": (
        "green chili",
        "green chilies",
        "chili",
        "हरी मिर्च",
        "मिर्च",
        "hari mirch",
        "mirch",
    ),
    "Red Chili": ("red chili", "लाल मिर्च", "lal mirch"),
    "Red Chili Powder": ("red chili powder", "लाल मिर्च पाउडर", "lal mirch powder"),
    "Oil": ("oil", "cooking oil", "vegetable oil", "ऑयल", "आयल", "तेल", "tel"),
    "Butter": ("butter", "मक्खन", "बटर", "makkhan"),
    "Ghee": ("ghee", "घी", "clarified butter"),
    "Cream": ("cream", "fresh cream", "milk cream", "क्रीम", "मलाई", "ताजी मलाई", "malai"),
    "Milk": ("milk", "दूध", "doodh"),
    "Yogurt": ("yogurt", "curd", "दही", "dahi"),
    "Paneer": ("paneer", "पनीर", "cottage cheese"),
    "Water": ("water", "पानी", "paani", "pani"),
    "Salt": ("salt", "नमक", "namak"),
    "Sugar": ("sugar", "चीनी", "शुगर", "cheeni"),
    "Cumin": ("cumin", "cumin seed", "cumin seeds", "जीरा", "jeera"),
    "Coriander": ("coriander", "fresh coriander", "coriander leaf", "coriander leaves", "cilantro", "हरा धनिया", "धनिया", "dhania", "hara dhaniya"),
    "Coriander Powder": ("coriander powder", "धनिया पाउडर", "dhania powder"),
    "Turmeric": ("turmeric", "हल्दी", "haldi"),
    "Turmeric Powder": ("turmeric powder", "हल्दी पाउडर", "haldi powder"),
    "Cinnamon": ("cinnamon", "cinnamon stick", "cinnamon sticks", "दालचीनी", "dalchini"),
    "Small Cardamom": ("small cardamom", "green cardamom", "cardamom", "छोटी इलायची", "इलायची", "elaichi", "chhoti elaichi"),
    "Black Cardamom": ("black cardamom", "बड़ी इलायची", "badi elaichi"),
    "Cloves": ("clove", "cloves", "लौंग", "laung"),
    "Black Peppercorns": ("black peppercorn", "black peppercorns", "peppercorn", "peppercorns", "black pepper", "काली मिर्च", "kali mirch"),
    "Bay Leaf": ("bay leaf", "bay leaves", "तेज पत्ता", "तेजपत्ता", "tej patta"),
    "Cashews": ("cashew", "cashews", "cashew nut", "cashew nuts", "काजू", "kaju"),
    "Melon Seeds": ("melon seed", "melon seeds", "muskmelon seed", "muskmelon seeds", "खरबूज बीज", "खरबूज के बीज", "खरबूजे के बीज", "magaz", "मगज"),
    "Dry Fenugreek Leaves": ("dry fenugreek leaves", "dried fenugreek leaves", "kasuri methi", "कसूरी मेथी", "कसूरी मैथी"),
    "Asafoetida": ("asafoetida", "हींग", "hing"),
    "Mustard Seeds": ("mustard seed", "mustard seeds", "सरसों", "राई", "rai", "sarson"),
    "All Purpose Flour": (
        "all purpose flour",
        "all-purpose flour",
        "refined flour",
        "refined wheat flour",
        "maida",
        "मैदा",
    ),
    "Carom Seed": ("carom seed", "carom seeds", "ajwain", "अजवाइन"),
    "Gram Flour": ("gram flour", "chickpea flour", "besan", "बेसन"),
    "Semolina": ("semolina", "sooji", "suji", "rava", "सूजी", "रवा"),
    "Garam Masala": ("garam masala", "गरम मसाला"),
    "Garam Masala Powder": ("garam masala powder", "गरम मसाला पाउडर"),
    "Cumin Powder": ("cumin powder", "roasted cumin powder", "jeera powder", "जीरा पाउडर", "भुना जीरा पाउडर"),
    "Tamarind": ("tamarind", "इमली", "imli"),
}

_EQUIVALENT_LOOKUP: dict[str, str] = {
    alias.lower(): canonical
    for canonical, aliases in _GENERAL_CULINARY_EQUIVALENTS.items()
    for alias in aliases
}

# Preparation forms and culinary roles extracted separately from base ingredient identity.
_PREPARATION_PHRASES: tuple[str, ...] = (
    "finely chopped",
    "roughly chopped",
    "coarsely ground",
    "freshly ground",
    "cut into large pieces",
    "cut into small pieces",
    "cut into pieces",
    "lightly crushed",
    "finely sliced",
    "thinly sliced",
    "deep fried",
    "pan fried",
    "dry roasted",
    "grated",
    "cubed",
    "cubes",
    "diced",
    "chopped",
    "sliced",
    "slices",
    "halved",
    "quartered",
    "minced",
    "julienned",
    "shredded",
    "mashed",
    "pureed",
    "crushed",
    "peeled",
    "seeded",
    "deseeded",
    "boiled",
    "steamed",
    "blanched",
    "soaked",
    "roasted",
    "toasted",
    "melted",
    "whisked",
    "beaten",
    "strained",
    "warm",
    "chilled",
    "pieces",
)

_ROLE_PATTERN = re.compile(
    r"\b(?:for\s+(?:grating|garnish|garnishing|tempering|tadka|marination|marinade|frying|serving|boiling|grinding)|to\s+taste|optional)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class NormalizedIngredientInfo:
    """Structured normalization outcome preserving original text, base identity, forms, roles, and ambiguity."""

    original_name: str
    base_name: str
    canonical_key: str
    preparation_forms: tuple[str, ...]
    roles: tuple[str, ...]
    is_ambiguous: bool
    ambiguity_reason: str | None
    candidate_identities: tuple[str, ...]
    cross_script_key: str = ""
    alternate_keys: tuple[str, ...] = ()


_DEVANAGARI_INDEPENDENT_VOWELS: dict[str, str] = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o",
}

_DEVANAGARI_MATRAS: dict[str, str] = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o",
    "्": "",  # virama / halant suppresses inherent 'a'
}

_DEVANAGARI_CONSONANTS: dict[str, str] = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f", "य़": "y",
}

_DEVANAGARI_NASALS: dict[str, str] = {"ं": "n", "ँ": "n", "ः": "h"}

_IDENTITY_MODIFIER_TOKENS: frozenset[str] = frozenset(
    {
        "black", "white", "green", "red", "yellow", "brown", "sweet", "sour",
        "dry", "dried", "fresh", "whole", "powder", "seed", "seeds", "oil",
        "paste", "sauce", "flour", "dal", "lentil", "leaf", "leaves", "salt",
        "sugar", "milk", "cream", "butter", "cheese", "stock", "broth",
        "kala", "kaala", "safed", "hara", "hari", "lal", "laal", "peela", "meetha",
    }
)


def transliterate_devanagari_to_latin(text: str) -> str:
    """Deterministically transliterate Devanagari text into Roman characters for cross-script matching."""
    nfkc = unicodedata.normalize("NFC", text)
    out: list[str] = []
    i = 0
    length = len(nfkc)
    while i < length:
        ch = nfkc[i]
        # Check two-char nukta consonant first
        if i + 1 < length and nfkc[i + 1] == "़" and nfkc[i : i + 2] in _DEVANAGARI_CONSONANTS:
            base = _DEVANAGARI_CONSONANTS[nfkc[i : i + 2]]
            i += 2
        elif ch in _DEVANAGARI_CONSONANTS:
            base = _DEVANAGARI_CONSONANTS[ch]
            i += 1
        elif ch in _DEVANAGARI_INDEPENDENT_VOWELS:
            out.append(_DEVANAGARI_INDEPENDENT_VOWELS[ch])
            i += 1
            continue
        elif ch in _DEVANAGARI_NASALS:
            out.append(_DEVANAGARI_NASALS[ch])
            i += 1
            continue
        elif ch == "़":
            i += 1
            continue
        else:
            out.append(ch)
            i += 1
            continue

        out.append(base)
        if i < length and nfkc[i] in _DEVANAGARI_MATRAS:
            out.append(_DEVANAGARI_MATRAS[nfkc[i]])
            i += 1
        elif i < length and nfkc[i] in _DEVANAGARI_CONSONANTS:
            # Word-medial consonant without matra gets schwa only if another consonant follows.
            out.append("a")
        elif i < length and nfkc[i] in _DEVANAGARI_NASALS:
            out.append("a")

    return "".join(out)


def _phonetic_token_skeleton(token: str) -> str:
    """Reduce a Romanized culinary token to a conservative cross-lingual phonetic skeleton."""
    t = token.lower()
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        t = singularize_english_phrase(t)
    # Aspirated consonant & vowel equivalence across Hinglish / English
    for src, dst in (
        ("chh", "c"),
        ("ch", "c"),
        ("sh", "s"),
        ("ph", "f"),
        ("bh", "b"),
        ("kh", "k"),
        ("gh", "g"),
        ("th", "t"),
        ("dh", "d"),
        ("jh", "j"),
        ("qu", "k"),
        ("ck", "k"),
        ("aa", "a"),
        ("ee", "i"),
        ("ii", "i"),
        ("oo", "u"),
        ("uu", "u"),
        ("w", "v"),
        ("z", "j"),
    ):
        t = t.replace(src, dst)
    # Collapse repeated adjacent characters
    t = re.sub(r"(.)\1+", r"\1", t)
    # Strip medial short vowels after the initial char while retaining leading vowel + consonants
    if len(t) > 2:
        t = t[0] + re.sub(r"[aeiouy]", "", t[1:])
    return t


def cross_script_phonetic_key(text: str) -> str:
    """Compute a dictionary-free cross-script phonetic key preserving word boundaries."""
    cleaned = clean_unicode_text(text)
    if not cleaned:
        return ""
    latin = transliterate_devanagari_to_latin(cleaned)
    spelled = apply_safe_spelling_normalization(latin).lower()
    words = [w for w in re.findall(r"[a-z0-9]+", spelled) if w]
    if not words:
        return ""
    skeletons = [_phonetic_token_skeleton(w) for w in words]
    return " ".join(s for s in skeletons if s)


def _extract_identity_modifiers(text: str) -> frozenset[str]:
    cleaned = apply_safe_spelling_normalization(
        transliterate_devanagari_to_latin(clean_unicode_text(text))
    ).lower()
    words = set(re.findall(r"[a-z0-9]+", cleaned))
    return frozenset(w for w in words if w in _IDENTITY_MODIFIER_TOKENS)


def can_merge_cross_lingual_entities(
    info_a: NormalizedIngredientInfo,
    info_b: NormalizedIngredientInfo,
) -> bool:
    """Determine safely whether two normalized ingredient entries denote the same ingredient."""
    if info_a.is_ambiguous or info_b.is_ambiguous:
        return False
    if info_a.canonical_key == info_b.canonical_key:
        return True
    if info_a.canonical_key in info_b.alternate_keys or info_b.canonical_key in info_a.alternate_keys:
        mods_a = _extract_identity_modifiers(info_a.base_name)
        mods_b = _extract_identity_modifiers(info_b.base_name)
        if mods_a == mods_b:
            return True

    key_a = info_a.cross_script_key
    key_b = info_b.cross_script_key
    if not key_a or not key_b:
        return False

    compact_a = key_a.replace(" ", "")
    compact_b = key_b.replace(" ", "")
    if len(compact_a) < 3 or len(compact_b) < 3:
        return False

    # Require compatible modifiers so e.g. Black Salt never merges with Salt,
    # and Chili never merges with Chili Powder.
    mods_a = _extract_identity_modifiers(info_a.base_name)
    mods_b = _extract_identity_modifiers(info_b.base_name)
    if mods_a != mods_b:
        return False

    return key_a == key_b or (
        len(compact_a) >= 5 and len(compact_b) >= 5 and compact_a == compact_b
    )


def choose_preferred_canonical_name(
    info_a: NormalizedIngredientInfo,
    info_b: NormalizedIngredientInfo,
) -> str:
    """Choose readable canonical display name (preferring English/Romanized over raw Devanagari)."""
    a_latin = any("a" <= ch.lower() <= "z" for ch in info_a.base_name)
    b_latin = any("a" <= ch.lower() <= "z" for ch in info_b.base_name)
    if a_latin and not b_latin:
        return info_a.base_name
    if b_latin and not a_latin:
        return info_b.base_name
    # If both are Latin, prefer standard culinary lexicon match if present
    if info_a.base_name in _GENERAL_CULINARY_EQUIVALENTS:
        return info_a.base_name
    if info_b.base_name in _GENERAL_CULINARY_EQUIVALENTS:
        return info_b.base_name
    return info_a.base_name


def clean_unicode_text(value: str) -> str:
    """Apply Unicode NFC normalization, zero-width cleanup, punctuation normalization, and whitespace collapse."""
    normalized = unicodedata.normalize("NFC", value)
    normalized = _ZERO_WIDTH_RE.sub("", normalized)
    normalized = (
        normalized.replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized.strip(".,;:!?\"'")


def apply_safe_spelling_normalization(text: str) -> str:
    """Normalize common safe culinary spelling variants without conflating distinct ingredients."""
    updated = text
    for pattern, replacement in _SAFE_SPELLING_REPLACEMENTS:
        updated = pattern.sub(replacement, updated)
    # Normalize hyphens between words when not numeric ranges (e.g., star-anise -> star anise).
    updated = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", updated)
    return re.sub(r"\s+", " ", updated).strip()


def singularize_english_phrase(text: str) -> str:
    """Safely singularize regular plural English trailing nouns for matching variations."""
    words = text.split()
    if not words:
        return text
    last = words[-1]
    lower_last = last.lower()
    if len(lower_last) <= 3 or lower_last.endswith(("ss", "us", "is", "ous")):
        return text
    if lower_last.endswith("ies") and len(lower_last) > 4:
        words[-1] = last[:-3] + "y"
    elif lower_last.endswith(("oes", "ches", "shes", "xes", "zes")) and len(lower_last) > 4:
        words[-1] = last[:-2]
    elif lower_last.endswith("leaves"):
        words[-1] = last[:-6] + "leaf"
    elif lower_last.endswith("s"):
        words[-1] = last[:-1]
    return " ".join(words)


def _format_display_name(cleaned_text: str) -> str:
    """Format unknown ingredient names nicely while preserving non-ASCII scripts untouched."""
    if not cleaned_text:
        return "Unknown"
    if any("a" <= ch.lower() <= "z" for ch in cleaned_text):
        return cleaned_text.title()
    return cleaned_text


def _strip_forms_and_roles(text: str) -> tuple[str, list[str], list[str]]:
    """Extract preparation forms and culinary roles while returning residual base text."""
    working = text
    forms: list[str] = []
    roles: list[str] = []

    def _add_unique(target: list[str], item: str) -> None:
        cleaned = re.sub(r"\s+", " ", item.strip().lower())
        if cleaned and cleaned not in target:
            target.append(cleaned)

    # First inspect parenthetical annotations for roles, forms, or transliterations.
    retained_parens: list[str] = []
    for match in _PAREN_GROUP_RE.finditer(working):
        inner = clean_unicode_text(match.group(1))
        if not inner:
            continue
        inner_spell = apply_safe_spelling_normalization(inner)
        if _ROLE_PATTERN.fullmatch(inner_spell) or _ROLE_PATTERN.search(inner_spell):
            for rm in _ROLE_PATTERN.finditer(inner_spell):
                _add_unique(roles, rm.group(0))
            remainder = _ROLE_PATTERN.sub(" ", inner_spell).strip()
            if remainder:
                # Residual inside paren might be a form (e.g. "50g, grated")
                for phrase in _PREPARATION_PHRASES:
                    if re.search(rf"\b{re.escape(phrase)}\b", remainder, re.IGNORECASE):
                        _add_unique(forms, phrase)
            continue

        # Check if parenthetical is purely a preparation form (e.g., "(finely chopped)", "(grated)", "(pieces)").
        inner_low = inner_spell.lower()
        if any(inner_low == phrase for phrase in _PREPARATION_PHRASES):
            _add_unique(forms, inner_low)
            continue

        # If not purely a form/role, keep for bilingual/disjunction analysis.
        retained_parens.append(inner)

    working = _PAREN_GROUP_RE.sub(" ", working)
    working = re.sub(r"\s+", " ", working).strip()

    # Extract standalone role expressions in the main string.
    for rm in _ROLE_PATTERN.finditer(working):
        _add_unique(roles, rm.group(0))
    working = _ROLE_PATTERN.sub(" ", working)

    # Extract preparation phrases only when residual ingredient text remains non-empty.
    for phrase in _PREPARATION_PHRASES:
        pat = re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)", re.IGNORECASE)
        if pat.search(working):
            candidate = re.sub(r"\s+", " ", pat.sub(" ", working)).strip(" ,-/")
            if candidate:
                _add_unique(forms, phrase)
                working = candidate

    working = re.sub(r"\s+", " ", working).strip(" ,-/")
    # Reattach non-form/non-role parentheticals only when needed by caller via retained_parens;
    # here return base residual plus extracted forms/roles.
    if not working and retained_parens:
        working = retained_parens[0]
    return working, forms, roles


def _lookup_base_identity(text: str) -> str:
    """Resolve text via general culinary lexicon or clean recipe-agnostic normalization."""
    cleaned = clean_unicode_text(text)
    if not cleaned:
        return "Unknown"

    spelled = apply_safe_spelling_normalization(cleaned)
    lowered = spelled.lower()

    if lowered in _EQUIVALENT_LOOKUP:
        return _EQUIVALENT_LOOKUP[lowered]

    singular = singularize_english_phrase(lowered)
    if singular in _EQUIVALENT_LOOKUP:
        return _EQUIVALENT_LOOKUP[singular]

    # Check non-form parenthetical fallback only if original raw had one (handled by caller).
    return _format_display_name(singular if any("a" <= ch <= "z" for ch in lowered) else cleaned)


def parse_ingredient_name(raw_name: str) -> NormalizedIngredientInfo:
    """Normalize an arbitrary ingredient string while preserving original name, forms, roles, and ambiguity."""
    cleaned_original = clean_unicode_text(raw_name)
    if not cleaned_original:
        return NormalizedIngredientInfo(
            original_name=raw_name,
            base_name="Unknown",
            canonical_key="unknown",
            preparation_forms=(),
            roles=(),
            is_ambiguous=False,
            ambiguity_reason=None,
            candidate_identities=(),
        )

    # Check explicit uncertainty markers or multi-option disjunctions before stripping/guessing.
    has_question_uncertainty = "?" in raw_name
    paren_matches = [clean_unicode_text(m.group(1)) for m in _PAREN_GROUP_RE.finditer(cleaned_original)]
    base_residual, forms, roles = _strip_forms_and_roles(cleaned_original)

    # Detect disjunctions in main residual OR inside parentheticals (e.g. "Paneer or Tofu", "Seeds (A/B)").
    disjunction_parts: list[str] = []
    if _DISJUNCTION_RE.search(base_residual):
        disjunction_parts.extend(
            p.strip() for p in _DISJUNCTION_RE.split(base_residual) if p.strip()
        )
    else:
        for p_text in paren_matches:
            if _DISJUNCTION_RE.search(p_text):
                disjunction_parts.extend(
                    p.strip() for p in _DISJUNCTION_RE.split(p_text) if p.strip()
                )

    bilingual_slash_alt_keys: list[str] = []
    if len(disjunction_parts) >= 2:
        resolved_infos: list[NormalizedIngredientInfo] = []
        resolved_parts: list[str] = []
        for part in disjunction_parts:
            part_base, _, _ = _strip_forms_and_roles(part)
            ident = _lookup_base_identity(part_base or part)
            p_info = NormalizedIngredientInfo(
                original_name=part,
                base_name=ident,
                canonical_key=ident.lower(),
                preparation_forms=(),
                roles=(),
                is_ambiguous=False,
                ambiguity_reason=None,
                candidate_identities=(ident,),
                cross_script_key=cross_script_phonetic_key(part_base or part),
            )
            merged_existing = next(
                (existing for existing in resolved_infos if can_merge_cross_lingual_entities(existing, p_info)),
                None,
            )
            if merged_existing is None:
                resolved_infos.append(p_info)
                resolved_parts.append(ident)
            else:
                bilingual_slash_alt_keys.append(p_info.canonical_key)
                bilingual_slash_alt_keys.append(merged_existing.canonical_key)
                preferred = choose_preferred_canonical_name(merged_existing, p_info)
                idx = resolved_infos.index(merged_existing)
                resolved_parts[idx] = preferred

        if len(resolved_parts) >= 2:
            # Distinct options cannot be collapsed silently into one confirmed ingredient.
            ambiguous_display = _format_display_name(apply_safe_spelling_normalization(cleaned_original))
            return NormalizedIngredientInfo(
                original_name=raw_name.strip() or raw_name,
                base_name=ambiguous_display,
                canonical_key=f"ambiguous:{ambiguous_display.lower()}",
                preparation_forms=tuple(forms),
                roles=tuple(roles),
                is_ambiguous=True,
                ambiguity_reason=(
                    f"Ambiguous alternative/disjunctive ingredient options: {', '.join(resolved_parts)}."
                ),
                candidate_identities=tuple(resolved_parts),
            )
        if len(resolved_parts) == 1 and _DISJUNCTION_RE.search(base_residual):
            base_residual = resolved_parts[0]

    # Try resolving base_residual first, then bilingual parenthetical alias if residual isn't in lexicon.
    base_identity = _lookup_base_identity(base_residual)
    alternate_keys: list[str] = list(bilingual_slash_alt_keys)
    spelled_res_low = apply_safe_spelling_normalization(base_residual).lower()
    for p_text in paren_matches:
        p_clean = apply_safe_spelling_normalization(clean_unicode_text(p_text)).lower()
        p_ident = _lookup_base_identity(p_text)
        if p_ident and p_ident.lower() != base_identity.lower():
            alternate_keys.append(p_ident.lower())
        if (
            spelled_res_low not in _EQUIVALENT_LOOKUP
            and singularize_english_phrase(spelled_res_low) not in _EQUIVALENT_LOOKUP
        ):
            if p_clean in _EQUIVALENT_LOOKUP:
                base_identity = _EQUIVALENT_LOOKUP[p_clean]
                break
            p_sing = singularize_english_phrase(p_clean)
            if p_sing in _EQUIVALENT_LOOKUP:
                base_identity = _EQUIVALENT_LOOKUP[p_sing]
                break

    phonetic_target = base_identity if base_identity in _GENERAL_CULINARY_EQUIVALENTS else base_residual
    phonetic_key = cross_script_phonetic_key(phonetic_target)

    if has_question_uncertainty:
        return NormalizedIngredientInfo(
            original_name=raw_name.strip() or raw_name,
            base_name=base_identity,
            canonical_key=f"ambiguous:{base_identity.lower()}",
            preparation_forms=tuple(forms),
            roles=tuple(roles),
            is_ambiguous=True,
            ambiguity_reason="Explicit uncertainty marker ('?') present in ingredient name.",
            candidate_identities=(base_identity,),
            cross_script_key="",
            alternate_keys=(),
        )

    return NormalizedIngredientInfo(
        original_name=raw_name.strip() or raw_name,
        base_name=base_identity,
        canonical_key=base_identity.lower(),
        preparation_forms=tuple(forms),
        roles=tuple(roles),
        is_ambiguous=False,
        ambiguity_reason=None,
        candidate_identities=(base_identity,),
        cross_script_key=phonetic_key,
        alternate_keys=tuple(dict.fromkeys(alternate_keys)),
    )


def normalize_ingredient_name(raw_name: str) -> str:
    """Return normalized base ingredient identity while accepting unknown and cross-lingual inputs."""
    return parse_ingredient_name(raw_name).base_name


def normalize_ingredient_key(raw_name: str | None) -> str:
    """Return a stable lowercase key for same-ingredient grouping across arbitrary ingredients."""
    if not raw_name or not raw_name.strip():
        return ""
    return parse_ingredient_name(raw_name).canonical_key


def make_ingredient_id(canonical_name: str) -> str:
    """Build a collision-safe ingredient_id for both Latin and non-Latin unknown ingredients."""
    slug = re.sub(r"[^a-z0-9]+", "_", canonical_name.lower()).strip("_")
    if slug:
        return f"ing_{slug}"
    digest = hashlib.sha1(canonical_name.encode("utf-8")).hexdigest()[:8]
    return f"ing_u_{digest}"


def extract_culinary_lexicon_hints(text: str) -> list[str]:
    """Scan free-form text against general culinary terms sorted longest-first."""
    cleaned = apply_safe_spelling_normalization(clean_unicode_text(text)).lower()
    found: list[str] = []
    for alias, canonical in _ORDERED_LEXICON_HINTS:
        if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", cleaned):
            if canonical not in found:
                found.append(canonical)
    return found


def aliases_for_canonical(canonical_name: str) -> tuple[str, ...]:
    """Return known aliases for general culinary ingredients, or the canonical lowercase name."""
    if canonical_name in _GENERAL_CULINARY_EQUIVALENTS:
        return _GENERAL_CULINARY_EQUIVALENTS[canonical_name]
    parsed = parse_ingredient_name(canonical_name)
    variants = {canonical_name.lower(), parsed.base_name.lower()}
    if parsed.base_name in _GENERAL_CULINARY_EQUIVALENTS:
        variants.update(a.lower() for a in _GENERAL_CULINARY_EQUIVALENTS[parsed.base_name])
    return tuple(sorted(variants))


_ORDERED_LEXICON_HINTS: tuple[tuple[str, str], ...] = tuple(
    sorted(
        (
            (alias, canonical)
            for canonical, aliases in _GENERAL_CULINARY_EQUIVALENTS.items()
            for alias in aliases
            if len(alias) >= 4
        ),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )
)
