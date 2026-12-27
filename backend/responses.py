"""Public projections. Database columns and protected bindings never pass through."""

from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field, model_validator

from .models import Signup

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    has_more: bool
    next_cursor: str | None


class Token(BaseModel):
    token: str


class SavedProfile(Signup):
    address: str
    location_source: str
    lat: float
    lng: float
    allergens_acknowledged: bool
    revision: int


class ProfileResult(BaseModel):
    profile: SavedProfile
    onboarding_complete: bool


class ChangedProfile(BaseModel):
    profile: SavedProfile
    cart_blockers: list[str]
    review_invalidated: bool


class Restaurant(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool


class Listing(BaseModel):
    dish_id: str
    restaurant_id: str
    name: str
    price: int
    rating: float
    veg_type: str
    spice_level: int
    jain_friendly: bool
    allergens: list[str]
    eligible: bool
    prep_minutes: int
    eta_minutes: int


class Match(Restaurant):
    matching_dishes: list[Listing]


class Menu(BaseModel):
    restaurant: Restaurant
    dishes: Page[Listing]


class Line(BaseModel):
    dish_id: str
    name: str
    quantity: int = Field(ge=1, le=99)
    unit_price: int = Field(gt=0)
    line_total: int
    allergens: list[str]
    veg_type: str
    spice_level: int
    blockers: list[str]


class Cart(BaseModel):
    cart_id: str
    version: int
    restaurant_id: str | None
    restaurant_name: str | None
    lines: list[Line]
    total: int
    eta_minutes: int | None
    effective_cap: int | None
    blockers: list[str]
    constraints: dict

    @model_validator(mode="after")
    def check_total(self):
        if (
            any(l.line_total != l.quantity * l.unit_price for l in self.lines)
            or sum(l.line_total for l in self.lines) != self.total
        ):
            raise ValueError("Inconsistent prices")
        return self


class Edited(Cart):
    request_id: str


class Terms(Cart):
    profile_revision: int
    destination_summary: str
    fees: int


class Review(Terms):
    request_id: str
    confirmation_id: str
    stage: Literal["FIRST", "SECOND"]
    expires_at: datetime
    requires_second_confirmation: bool


class Challenge(Review):
    code: Literal["SECOND_CONFIRMATION_REQUIRED"]
    stage: Literal["SECOND"]


class Event(BaseModel):
    state: Literal[
        "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"
    ]
    time: datetime


class Receipt(Terms):
    order_id: str
    status: str
    placed_at: datetime
    observed_at: datetime
    can_cancel: bool
    cancelled_at: datetime | None
    simulated: Literal[True]
    timeline: list[Event]


class Committed(Receipt):
    request_id: str


class PastLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    veg_type: str
    spice_level: int


class PastOrder(BaseModel):
    order_id: str
    placed_at: datetime
    delivered_at: datetime
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    total: int
    lines: list[PastLine]


class Favourite(BaseModel):
    name: str
    orders: int


class Favourites(BaseModel):
    orders_counted: int
    dishes: list[Favourite]
    restaurants: list[Favourite]
    cuisines: list[Favourite]


class OrderHistory(Page[PastOrder]):
    favourites: Favourites


class Operation(BaseModel):
    action: str
    updated_at: datetime
    order_id: str | None
    status: Literal["COMMITTED"]
