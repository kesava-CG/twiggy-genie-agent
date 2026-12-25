"""Diet, allergen and budget rules enforced in code."""

from backend.app.errors import CommerceError
from backend.app.models import Dish, Profile
from backend.app.schemas.dataset import KNOWN_ALLERGENS

RECONFIRM_TOTAL = 2000


def normalize_allergens(allergens: list[str]) -> list[str]:
    unknown = sorted(set(allergens) - KNOWN_ALLERGENS)
    if unknown:
        raise CommerceError(422, f"Unknown allergens: {', '.join(unknown)}")
    return list(allergens)


def dish_allowed_for_diet(diet: str, dish: Dish) -> bool:
    if diet == "nonveg":
        return True
    if diet == "veg":
        return dish.veg_type == "veg"
    if diet == "eggetarian":
        return dish.veg_type in {"veg", "egg"}
    if diet == "jain":
        return dish.jain_friendly
    return False


def assert_dish_allowed(profile: Profile, dish: Dish) -> None:
    if not dish_allowed_for_diet(profile.diet, dish):
        raise CommerceError(409, f"Dish {dish.id} does not match diet {profile.diet}")
    blocked = sorted(set(profile.allergens) & set(dish.allergens))
    if blocked:
        raise CommerceError(409, f"Dish {dish.id} contains allergen {blocked[0]}")


def needs_reconfirmation(total: int, budget: int | None) -> bool:
    if total > RECONFIRM_TOTAL:
        return True
    return budget is not None and total > budget
