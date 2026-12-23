"""The yes-check in front of place_order: the model may ask for an order, code decides.

place_order runs only when all of these hold, read from the server-side history:
1. a preview_order succeeded earlier in this conversation (the latest one counts),
2. the user has written since that preview, and their latest message is a plain yes,
3. place_order names that preview's confirmation_id,
4. for a total above Rs 2,000 or over budget: the user confirmed twice after the
   preview, or once with the exact total in the message.

"Plain yes" is a closed vocabulary: every word of the message must be a yes word or
filler. "yes but add a coke" or "haan, lekin 2 kar do" contain other words, so they are
not a yes and the model must handle the change first. A message that is not
recognised costs one more question; a wrong "yes" would place an unwanted order.
The server's confirmation id (D-017) still applies after this check.
"""

import json
import re
from dataclasses import dataclass

from app.errors import AppError

# At least one of these must appear.
YES_WORDS = {
    "yes", "yeah", "yea", "yep", "yup", "y", "ya", "confirm", "confirmed", "ok", "okay", "okk", "k",
    "sure", "done", "proceed", "go", "absolutely", "definitely", "perfect",
    "haan", "han", "haa", "ha", "haanji", "hanji", "ji", "bilkul", "theek", "thik", "thick",
    "kardo", "karo", "karde", "kar", "chalo", "pakka",
    "हाँ", "हां", "हा", "जी", "ठीक", "करो", "कर",
}
# Allowed around them, but not a yes on their own.
FILLER_WORDS = {
    "please", "pls", "plz", "it", "the", "order", "my", "now", "ahead", "that", "this", "its", "is",
    "place", "book", "fine", "good", "great", "looks", "sounds", "all", "set", "lets", "let", "us",
    "do", "de", "dijiye", "dijie", "hai", "h", "na", "bhai", "thanks", "thank", "you", "rs", "inr",
    "दो", "दीजिए", "है",
}
MAX_WORDS = 10
_PUNCT = re.compile(r"[\s.,!?;:\"'()\[\]{}…\-_/₹]+")


def _words(text: str) -> list[str]:
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower())  # 2,150 -> 2150
    return [w for w in _PUNCT.split(text) if w]


def is_plain_yes(text: str, total: int | None = None) -> bool:
    words = _words(text)
    if not words or len(words) > MAX_WORDS:
        return False
    allowed_number = str(total) if total is not None else None
    for w in words:
        if w not in YES_WORDS and w not in FILLER_WORDS and w != allowed_number:
            return False
    return any(w in YES_WORDS for w in words)


def mentions_total(text: str, total: int) -> bool:
    return str(total) in _words(text)


@dataclass
class Preview:
    confirmation_id: str
    total: int
    requires_extra_confirmation: bool
    index: int  # position in the history, to find the user's messages after it


def latest_preview(history: list[dict]) -> Preview | None:
    """The last successful preview_order in the history (entries: role, kind, content)."""
    calls: dict[str, str] = {}
    found = None
    for i, entry in enumerate(history):
        for block in entry["content"]:
            if block.get("type") == "tool_use":
                calls[block["id"]] = block["name"]
            elif (block.get("type") == "tool_result" and calls.get(block["tool_use_id"]) == "preview_order"
                  and not block.get("is_error")):
                data = json.loads(block["content"])
                found = Preview(data["confirmation_id"], data["total"],
                                data["requires_extra_confirmation"], i)
    return found


def check_place_order(history: list[dict], args: dict) -> dict:
    """Returns the arguments to call place_order with, or raises AppError."""
    preview = latest_preview(history)
    if preview is None:
        raise AppError("USER_HAS_NOT_CONFIRMED", "No order preview has been shown to the user yet.",
                       "Call preview_order, show the user the preview, and wait for a plain yes.")
    if args.get("confirmation_id") != preview.confirmation_id:
        raise AppError("USER_HAS_NOT_CONFIRMED",
                       "place_order must use the confirmation_id of the latest preview the user saw.",
                       f"Use confirmation_id {preview.confirmation_id}, or preview again if the cart changed.")
    replies = [e["content"][0]["text"] for e in history[preview.index + 1:] if e["kind"] == "text"]
    if not replies or not is_plain_yes(replies[-1], preview.total):
        raise AppError("USER_HAS_NOT_CONFIRMED", "The user has not said yes to this preview.")
    if preview.requires_extra_confirmation:
        yeses = [t for t in replies if is_plain_yes(t, preview.total)]
        if len(yeses) < 2 and not mentions_total(replies[-1], preview.total):
            raise AppError("USER_HAS_NOT_RECONFIRMED",
                           f"The total Rs {preview.total} needs a second confirmation from the user.")
        # The user confirmed this exact total; pass it so the server's own check matches.
        return {**args, "confirmed_total": preview.total}
    return args
