"""Two tools only the Genie agent has: read the profile (with the usual order), and tighten
preferences. Both are G2 memory.

They are not on the MCP server, whose tool list the brief fixes. update_preferences can
only make the rules stricter (D-016): add an allergen, a stricter diet, a lower budget.
Removing an allergen, relaxing the diet or raising the budget is refused with
SAFETY_CHANGE_NEEDS_BROWSER, so a misread message or text planted in restaurant data
can never switch a safety rule off. The user does that on the profile page.
"""

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.auth.eval_token import ALLERGEN_ALIASES, DIET_ALIASES
from app.auth.locations import normalise_key
from app.commerce.usual import find_usual
from app.db.models import Diet, User
from app.errors import AppError
from app.guardrails.rules import loosening_changes

TOOLS = [
    {
        "name": "get_profile",
        "description": "The user's saved diet, allergens, city, delivery address and budget, and their usual "
                       "order: the restaurant they order from most (at least twice) with the dishes of the "
                       "last order there, re-checked against today's menu and profile (null if none). "
                       "Search and menus already apply diet and allergens; use this for 'my usual', to "
                       "answer questions about the profile, or before changing preferences.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "update_preferences",
        "description": "Save a lasting restriction the user states about themselves, such as 'I'm allergic to "
                       "prawns', 'I've gone vegetarian' or 'keep my orders under 500'. Not for one-off wishes "
                       "('no onions today'). Can only make rules stricter: removing an allergen, relaxing the "
                       "diet or raising the budget is refused; send the user to the profile page for that. "
                       "If the user says just 'nuts', ask whether they mean peanuts, tree nuts or both first.",
        "input_schema": {
            "type": "object",
            "properties": {
                "add_allergens": {
                    "type": "array", "items": {"type": "string"},
                    "description": "Allergens to add: dairy, gluten, soy, peanut, tree_nut, egg, shellfish "
                                   "(common words like milk, wheat, prawns also work).",
                },
                "diet": {"type": "string", "description": "New diet, only if stricter: veg, eggetarian, "
                                                          "jain or nonveg."},
                "budget": {"type": "integer", "minimum": 1, "description": "New per-order budget in rupees, "
                                                                            "only if lower than the current one."},
            },
            "additionalProperties": False,
        },
    },
]
NAMES = {t["name"] for t in TOOLS}


def profile(user: User) -> dict:
    return {"diet": user.diet.value, "allergens": sorted(user.allergens), "city": user.city,
            "area": user.area, "delivery_address": user.address_text, "budget": user.default_budget}


def _allergens(items: list[str]) -> set[str]:
    out = set()
    for item in items:
        found = ALLERGEN_ALIASES.get(normalise_key(item))
        if found is None:
            raise AppError("UNKNOWN_ALLERGEN", f"'{item}' is not an allergen Twiggy tracks.")
        out.update((found,) if isinstance(found, str) else found)
    return out


def run(db: Session, user: User, name: str, args: dict) -> dict:
    if name == "get_profile":
        found = find_usual(db, user, datetime.now(timezone.utc))
        return {**profile(user), "usual": found.model_dump(mode="json") if found else None}

    new_allergens = sorted(set(user.allergens) | _allergens(args.get("add_allergens") or []))
    new_diet = None
    if args.get("diet") is not None:
        value = DIET_ALIASES.get(normalise_key(args["diet"]))
        if value is None:
            raise AppError("UNKNOWN_DIET", f"'{args['diet']}' is not a diet Twiggy knows.")
        new_diet = Diet(value)
    problems = loosening_changes(user, new_diet, new_allergens)
    budget = args.get("budget")
    if budget is not None and user.default_budget is not None and budget > user.default_budget:
        problems.append(f"raise budget from {user.default_budget} to {budget}")
    if problems:
        raise AppError("SAFETY_CHANGE_NEEDS_BROWSER", "Refused: " + "; ".join(problems) + ".")

    user.allergens = new_allergens
    if new_diet is not None:
        user.diet = new_diet
    if budget is not None:
        user.default_budget = budget
    db.commit()
    return profile(user)
