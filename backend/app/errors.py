"""Every error the commerce API and MCP tools can return, in one place.

Codes are fixed UPPER_SNAKE strings. Clients (the Genie agent, Claude Desktop,
the graders' tests) can rely on them, so they never change spelling or case.
Each error carries a human message and a hint: what the caller should do next.

Response body: {"error": {"code": "...", "message": "...", "hint": "..."}}
"""

from fastapi import Request
from fastapi.responses import JSONResponse

# code -> (HTTP status, default hint)
CODES: dict[str, tuple[int, str]] = {
    # auth (MCP endpoint)
    "UNAUTHORIZED": (401, "Send 'Authorization: Bearer <token>'. Get a token from the profile page "
                          "or POST /api/eval/token."),
    # not found
    "RESTAURANT_NOT_FOUND": (404, "Use search_restaurants to find a valid restaurant id."),
    "DISH_NOT_FOUND": (404, "Use get_menu to find a valid dish id."),
    "NOT_IN_CART": (404, "Use view_cart to see what is in the cart."),
    "ORDER_NOT_FOUND": (404, "Check the order id returned by place_order."),
    # guardrails: the user's safety rules
    "ALLERGEN_CONFLICT": (422, "Pick a dish without this allergen; get_menu marks safe dishes."),
    "DIET_CONFLICT": (422, "Pick a dish that fits the user's diet; get_menu marks safe dishes."),
    "SAFETY_CHANGE_NEEDS_BROWSER": (403, "Removing an allergen or relaxing the diet can only be done "
                                         "by the user on the profile page."),
    # restaurant and delivery
    "RESTAURANT_CLOSED": (409, "This restaurant takes no orders. Suggest an open one."),
    "OUTSIDE_HOURS": (409, "The restaurant is outside its opening hours. Suggest one that is open now."),
    "OUT_OF_DELIVERY_AREA": (422, "Only restaurants in the user's own city can deliver."),
    "UNKNOWN_CITY": (422, "Use one of the supported cities."),
    # cart
    "CART_HAS_OTHER_RESTAURANT": (409, "Ask the user. To start a new cart from this restaurant, "
                                       "call add_to_cart again with replace_cart=true."),
    "CART_EMPTY": (409, "Add dishes with add_to_cart first."),
    "QUANTITY_INVALID": (422, "Quantity per dish must be between 1 and 20."),
    # confirmation and orders
    "CONFIRMATION_INVALID": (409, "Call preview_order and use the confirmation id it returns."),
    "CONFIRMATION_EXPIRED": (409, "Confirmation ids last 10 minutes. Call preview_order again "
                                  "and show the user the new preview."),
    "CONFIRMATION_USED": (409, "This confirmation id already placed an order. Use track_order."),
    "CART_CHANGED": (409, "The cart changed after the preview. Call preview_order again and show "
                          "the user the new preview."),
    "EXTRA_CONFIRMATION_REQUIRED": (409, "Tell the user the exact total, ask again, and pass "
                                         "confirmed_total equal to that total."),
    "CANCEL_NOT_ALLOWED": (409, "Orders can be cancelled only before the restaurant starts preparing."),
}


class AppError(Exception):
    def __init__(self, code: str, message: str, hint: str | None = None):
        if code not in CODES:
            raise ValueError(f"Unknown error code {code}")  # keeps the list above complete
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = CODES[code][0]
        self.hint = hint or CODES[code][1]

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "hint": self.hint}


async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": exc.as_dict()})
