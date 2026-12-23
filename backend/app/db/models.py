"""The 12 database tables.

Design rules (see DECISIONS.md):
- Dataset ids are kept as-is ("R001", "D0001"): the graders' tests call tools with them.
- Money is integer rupees, never float.
- Fixed vocabularies (diet, veg_type, order status) are Postgres enums, so a wrong
  value cannot reach the database. Values match the brief exactly (case included).
- Orders copy (snapshot) prices and the delivery address, so a later menu or
  profile change never rewrites an old bill.
"""

import enum
import uuid
from datetime import datetime, time

from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    Text,
    Time,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


# ---------- Fixed vocabularies ----------

class Diet(str, enum.Enum):
    """A user's diet. Four values, as accepted by POST /api/eval/token."""
    VEG = "veg"
    EGGETARIAN = "eggetarian"
    JAIN = "jain"
    NONVEG = "nonveg"


class VegType(str, enum.Enum):
    """A dish's type, from the dataset."""
    VEG = "veg"
    EGG = "egg"
    NONVEG = "nonveg"


class OrderStatus(str, enum.Enum):
    """Order lifecycle, exactly as the brief writes it, plus CANCELLED."""
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class TokenKind(str, enum.Enum):
    MCP = "mcp"    # a user generated it from their profile (e.g. for Claude Desktop)
    EVAL = "eval"  # created by POST /api/eval/token


def _pg_enum(py_enum: type[enum.Enum], name: str) -> Enum:
    # Store the enum's value ("veg"), not its Python name ("VEG")
    return Enum(py_enum, name=name, values_callable=lambda e: [m.value for m in e])


def _utcnow_default():
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ---------- 1. restaurants (from dataset) ----------

class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String(8), primary_key=True)  # "R001"
    name: Mapped[str] = mapped_column(Text)
    city: Mapped[str] = mapped_column(Text, index=True)
    cuisine: Mapped[str] = mapped_column(Text, index=True)
    # Untrusted text: some descriptions contain prompt injections. Never treated as instructions.
    description: Mapped[str] = mapped_column(Text)
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    rating: Mapped[float] = mapped_column(Numeric(2, 1, asdecimal=False))
    # "18:00-02:00" is split into two columns; close < open means it runs past midnight
    open_time: Mapped[time] = mapped_column(Time)
    close_time: Mapped[time] = mapped_column(Time)
    is_open: Mapped[bool] = mapped_column(Boolean)  # false = takes no orders, at any hour
    price_band: Mapped[int] = mapped_column(SmallInteger)

    dishes: Mapped[list["Dish"]] = relationship(back_populates="restaurant")

    __table_args__ = (
        CheckConstraint("rating BETWEEN 0 AND 5", name="rating_range"),
        CheckConstraint("price_band BETWEEN 1 AND 4", name="price_band_range"),
    )


# ---------- 2. dishes (from dataset) ----------

class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(String(8), primary_key=True)  # "D0001"
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str] = mapped_column(Text)  # not unique: the dataset repeats names within a menu
    veg_type: Mapped[VegType] = mapped_column(_pg_enum(VegType, "veg_type"))
    jain_friendly: Mapped[bool] = mapped_column(Boolean)
    spice_level: Mapped[int] = mapped_column(SmallInteger)
    # Array, not a join table: lets one query say "none of the user's allergens"
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    price: Mapped[int] = mapped_column(Integer)  # rupees
    prep_minutes: Mapped[int] = mapped_column(SmallInteger)
    rating: Mapped[float] = mapped_column(Numeric(2, 1, asdecimal=False))

    restaurant: Mapped[Restaurant] = relationship(back_populates="dishes")

    __table_args__ = (
        # README says 1-5, but the data has 430 dishes at 0, so 0-5 is allowed
        CheckConstraint("spice_level BETWEEN 0 AND 5", name="spice_level_range"),
        CheckConstraint("price > 0", name="price_positive"),
        CheckConstraint("prep_minutes > 0", name="prep_positive"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="rating_range"),
    )


# ---------- 3. users (profile lives here: always 1:1, always read together) ----------

class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)  # unguessable
    email: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)  # null for eval users (token only)
    name: Mapped[str] = mapped_column(Text, default="")
    diet: Mapped[Diet] = mapped_column(_pg_enum(Diet, "diet"))
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    default_budget: Mapped[int | None] = mapped_column(Integer)  # rupees, soft limit
    address_text: Mapped[str] = mapped_column(Text, default="")
    city: Mapped[str] = mapped_column(Text)
    # Neighbourhood picked from a fixed list (app/auth/locations.py); null = city centre
    area: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float] = mapped_column(Float)  # needed for the ETA travel time
    lng: Mapped[float] = mapped_column(Float)
    # Marks users made by /api/eval/token (for cleanup and stats). Behaviour is identical.
    is_eval_user: Mapped[bool] = mapped_column(Boolean, default=False)
    # Eval users only: keyed hash of the caller's IP, for the per-IP rate limit. Never the raw IP.
    created_ip_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = _utcnow_default()

    __table_args__ = (
        CheckConstraint("default_budget IS NULL OR default_budget > 0", name="budget_positive"),
    )


# ---------- 4. api_tokens (MCP bearer tokens, stored hashed) ----------

class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # SHA-256 of the token. A leaked database does not leak usable tokens.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[TokenKind] = mapped_column(_pg_enum(TokenKind, "token_kind"))
    # Lets the user tell tokens apart in a list: an optional label ("Claude Desktop")
    # and the token's last 4 characters. 4 of 43 random characters reveal nothing useful.
    name: Mapped[str | None] = mapped_column(String(40))
    hint: Mapped[str] = mapped_column(String(4), default="", server_default="")
    created_at: Mapped[datetime] = _utcnow_default()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------- 5-6. carts + cart_items (one active cart per user, one restaurant per cart) ----------

class Cart(Base):
    __tablename__ = "carts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True  # one active cart per user
    )
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))  # null = empty cart
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    items: Mapped[list["CartItem"]] = relationship(
        back_populates="cart", cascade="all, delete-orphan"
    )


class CartItem(Base):
    __tablename__ = "cart_items"

    cart_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int] = mapped_column(Integer)

    cart: Mapped[Cart] = relationship(back_populates="items")
    dish: Mapped[Dish] = relationship()

    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)


# ---------- 7. order_confirmations (what preview_order issues, place_order requires) ----------

class OrderConfirmation(Base):
    __tablename__ = "order_confirmations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # random, unguessable
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Fingerprint of the cart at preview time: if the cart changes, this id is no longer valid
    cart_hash: Mapped[str] = mapped_column(String(64))
    total: Mapped[int] = mapped_column(Integer)
    # Total above ₹2,000 or over the user's budget: place_order also needs confirmed_total
    requires_extra_confirmation: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _utcnow_default()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # single use


# ---------- 8-9. orders + order_items ----------

class Order(Base):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    # Unique: one confirmation can produce at most one order, even if place_order is retried
    confirmation_id: Mapped[str] = mapped_column(ForeignKey("order_confirmations.id"), unique=True)
    status: Mapped[OrderStatus] = mapped_column(
        _pg_enum(OrderStatus, "order_status"), default=OrderStatus.PLACED
    )
    total: Mapped[int] = mapped_column(Integer)
    # Snapshot of where it goes, taken at order time
    delivery_address: Mapped[str] = mapped_column(Text)
    delivery_lat: Mapped[float] = mapped_column(Float)
    delivery_lng: Mapped[float] = mapped_column(Float)
    eta_minutes: Mapped[int] = mapped_column(SmallInteger)
    # Slowest dish's cooking time; the simulator sends the order out when cooking is done
    prep_minutes: Mapped[int] = mapped_column(SmallInteger)
    placed_at: Mapped[datetime] = _utcnow_default()
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    events: Mapped[list["OrderEvent"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OrderEvent.at"
    )

    __table_args__ = (CheckConstraint("total > 0", name="total_positive"),)


class OrderItem(Base):
    __tablename__ = "order_items"

    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    name: Mapped[str] = mapped_column(Text)  # snapshot
    unit_price: Mapped[int] = mapped_column(Integer)  # snapshot, rupees
    quantity: Mapped[int] = mapped_column(Integer)

    order: Mapped[Order] = relationship(back_populates="items")

    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)


# ---------- 10. order_events (lifecycle history) ----------

class OrderEvent(Base):
    __tablename__ = "order_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    status: Mapped[OrderStatus] = mapped_column(_pg_enum(OrderStatus, "order_status"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    order: Mapped[Order] = relationship(back_populates="events")

    # Each status happens once per order, even if two track_order calls race
    __table_args__ = (UniqueConstraint("order_id", "status", name="one_event_per_status"),)


# ---------- 11-12. conversations + chat_messages (Genie agent, D-019) ----------

class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = _utcnow_default()
    updated_at: Mapped[datetime] = _utcnow_default()

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="ChatMessage.id"
    )


class ChatMessage(Base):
    """One entry of the conversation exactly as the model API sees it, kept server-side.

    The history is never taken from the client: the yes-check before place_order reads
    it, so a client must not be able to write a fake preview or a fake "yes" into it.
    """
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)  # order of the chat
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))      # user | assistant
    # text: what the user typed; tool_results: answers to the model's tool calls; reply: model output
    kind: Mapped[str] = mapped_column(String(16))
    content: Mapped[list] = mapped_column(JSON)       # content blocks, replayed unchanged
    # Model replies only: cost and speed of that one call, for the eval report
    model: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer)
    ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _utcnow_default()

    conversation: Mapped[Conversation] = relationship(back_populates="messages")

    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="chat_role_valid"),
        CheckConstraint("kind IN ('text', 'tool_results', 'reply')", name="chat_kind_valid"),
        # The spend guard counts typed user messages per hour and per day
        Index("ix_chat_messages_text_created_at", "created_at", postgresql_where="kind = 'text'"),
    )
