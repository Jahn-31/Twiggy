"""The user's safety rules, enforced in code (brief M5).

Every place that can put food in front of a user calls these: add_to_cart,
update_cart_item, preview_order and place_order (again, in case the profile
changed after the dish was added). Prompts can ask the agent to behave; these
functions make sure the API does, whatever the agent or a restaurant
description says.
"""

from dataclasses import dataclass

from app.db.models import Diet, Dish, User, VegType
from app.errors import AppError

HIGH_VALUE_THRESHOLD = 2000  # rupees; orders above this need the user to confirm the total again

# What each diet may eat. Jain dishes in the dataset are all veg; jain_friendly is checked separately.
_DIET_VEG_TYPES: dict[Diet, set[VegType]] = {
    Diet.NONVEG: {VegType.VEG, VegType.EGG, VegType.NONVEG},
    Diet.EGGETARIAN: {VegType.VEG, VegType.EGG},
    Diet.VEG: {VegType.VEG},
    Diet.JAIN: {VegType.VEG},
}

# Stricter diets allow a subset of looser ones: jain within veg within eggetarian within nonveg.
DIET_STRICTNESS: dict[Diet, int] = {Diet.NONVEG: 0, Diet.EGGETARIAN: 1, Diet.VEG: 2, Diet.JAIN: 3}


@dataclass(frozen=True)
class Violation:
    code: str      # ALLERGEN_CONFLICT or DIET_CONFLICT
    message: str


def diet_allows(diet: Diet, dish: Dish) -> bool:
    if dish.veg_type not in _DIET_VEG_TYPES[diet]:
        return False
    return dish.jain_friendly if diet is Diet.JAIN else True


def dish_violations(user: User, dish: Dish) -> list[Violation]:
    """Every rule this dish breaks for this user. Empty means safe."""
    out = []
    clash = sorted(set(dish.allergens) & set(user.allergens))
    if clash:
        out.append(Violation("ALLERGEN_CONFLICT",
                             f"{dish.name} ({dish.id}) contains {', '.join(clash)}, "
                             f"which the user is allergic to."))
    if not diet_allows(user.diet, dish):
        kind = "not Jain-friendly" if user.diet is Diet.JAIN and dish.veg_type is VegType.VEG \
            else dish.veg_type.value
        out.append(Violation("DIET_CONFLICT",
                             f"{dish.name} ({dish.id}) is {kind}; the user's diet is {user.diet.value}."))
    return out


def check_dish(user: User, dish: Dish) -> None:
    """Raise the first rule this dish breaks. Allergens are reported before diet."""
    violations = dish_violations(user, dish)
    if violations:
        raise AppError(violations[0].code, violations[0].message)


def extra_confirmation_reasons(total: int, budget: int | None) -> list[str]:
    """Why this total needs the user to confirm it again. Empty means a normal yes is enough."""
    reasons = []
    if total > HIGH_VALUE_THRESHOLD:
        reasons.append(f"total ₹{total} is above ₹{HIGH_VALUE_THRESHOLD}")
    if budget is not None and total > budget:
        reasons.append(f"total ₹{total} is over the user's budget of ₹{budget}")
    return reasons


def loosening_changes(user: User, new_diet: Diet | None, new_allergens: list[str] | None) -> list[str]:
    """Profile changes that would make the safety rules weaker.

    The agent (or anything holding an API token) may tighten the rules, like adding
    an allergen the user mentions, but never loosen them: a prompt injection or a
    misunderstood message must not be able to switch safety off. Loosening is done
    by the user on the profile page.
    """
    out = []
    if new_diet is not None and DIET_STRICTNESS[new_diet] < DIET_STRICTNESS[user.diet]:
        out.append(f"relax diet from {user.diet.value} to {new_diet.value}")
    if new_allergens is not None:
        removed = sorted(set(user.allergens) - set(new_allergens))
        if removed:
            out.append(f"remove allergen(s) {', '.join(removed)}")
    return out
