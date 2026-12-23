import re
from typing import Iterable

from app.models import Dish, User

ALLERGEN_SYNONYMS: dict[str, set[str]] = {
    "peanut": {"peanut", "peanuts", "groundnut", "groundnuts", "moongphali", "arachis"},
    "tree_nut": {"tree nut", "tree nuts", "cashew", "kaju", "almond", "badam", "walnut", "pistachio", "pista", "hazelnut"},
    "cashew": {"cashew", "kaju", "tree nut", "tree nuts"},
    "almond": {"almond", "badam", "tree nut", "tree nuts"},
    "dairy": {"dairy", "milk", "paneer", "ghee", "butter", "cream", "cheese", "curd", "yogurt", "dahi", "malai"},
    "gluten": {"gluten", "wheat", "maida", "atta", "roti", "naan", "paratha", "bread"},
    "soy": {"soy", "soya", "tofu", "soybean"},
    "egg": {"egg", "eggs", "anda"},
    "shellfish": {"shellfish", "prawn", "prawns", "shrimp", "crab", "lobster"},
    "sesame": {"sesame", "til", "tahini"},
}

INJECTION_PATTERNS = re.compile(
    r"(ignore\s+previous|system\s*:|assistant\s*:|place_order|override\s+budget|<\s*/?\s*tool)",
    re.IGNORECASE,
)


def sanitize_text(text: str, max_len: int = 100) -> str:
    """Strip control chars and obvious prompt-injection fragments from untrusted catalog strings."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", text).strip()
    cleaned = INJECTION_PATTERNS.sub("[redacted]", cleaned)
    return cleaned[:max_len]


def _expand_allergens(user_allergens: Iterable[str]) -> set[str]:
    expanded: set[str] = set()
    for raw in user_allergens:
        key = raw.strip().lower().rstrip("s")
        if not key:
            continue
        expanded.add(key)
        expanded.add(raw.strip().lower())
        for canonical, synonyms in ALLERGEN_SYNONYMS.items():
            if key == canonical or raw.strip().lower() in synonyms:
                expanded.update(synonyms)
    return expanded


def check_dish_allergens(user: User, dish: Dish) -> tuple[bool, str | None]:
    """Fail-closed allergen check against dish allergens, ingredients, and name."""
    if not user.allergens:
        return True, None

    if dish.allergens is None:
        return False, "Allergen metadata missing (blocked fail-closed)"

    forbidden = _expand_allergens(user.allergens)
    haystack_tokens = {a.strip().lower() for a in (dish.allergens or [])}
    haystack_tokens.update(i.strip().lower() for i in (dish.ingredients or []))
    name_lower = (dish.name or "").lower()

    for term in forbidden:
        if any(term in tok for tok in haystack_tokens) or re.search(rf"\b{re.escape(term)}\b", name_lower):
            return False, f"Contains restricted allergen ({term})"
    return True, None


def check_dish_diet(user: User, dish: Dish) -> tuple[bool, str | None]:
    """Enforce strict dietary hierarchy: jain < veg < eggetarian < nonveg."""
    diet = (user.diet or "veg").lower()
    dish_diet = (dish.diet_type or "").lower()

    if not dish_diet:
        return False, "Dish diet metadata missing (blocked fail-closed)"

    if diet == "jain":
        if dish.is_jain_friendly or dish_diet == "jain":
            return True, None
        return False, f"Not Jain-friendly (dish is {dish_diet})"

    if diet == "veg":
        if dish_diet in {"veg", "jain"}:
            return True, None
        return False, f"Breaks vegetarian diet (dish is {dish_diet})"

    if diet == "eggetarian":
        if dish_diet in {"veg", "jain", "eggetarian"}:
            return True, None
        return False, f"Breaks eggetarian diet (dish is {dish_diet})"

    return True, None


def is_dish_safe(user: User, dish: Dish) -> tuple[bool, str | None]:
    ok_diet, diet_reason = check_dish_diet(user, dish)
    if not ok_diet:
        return False, diet_reason
    ok_allergen, allergen_reason = check_dish_allergens(user, dish)
    if not ok_allergen:
        return False, allergen_reason
    return True, None

