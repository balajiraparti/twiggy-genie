from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

Diet = Literal["veg", "nonveg", "jain", "eggetarian"]
City = Literal["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]
ID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Dish = Annotated[str, Field(pattern=r"^D[0-9]{4}$")]
Positive = Annotated[int, Field(gt=0, le=2147483647)]
Spice = Annotated[int, Field(ge=0, le=5)]
Rating = Annotated[float, Field(ge=0, le=5)]


def normalize(tags):
    values = set()
    for tag in tags:
        key = "_".join(tag.lower().split())
        key = {
            "peanuts": "peanut",
            "tree_nuts": "tree_nut",
            "eggs": "egg",
            "milk": "dairy",
            "soya": "soy",
        }.get(key, key)
        if key not in {
            "peanut",
            "egg",
            "dairy",
            "gluten",
            "shellfish",
            "soy",
            "tree_nut",
        }:
            raise ValueError("Unsupported allergen")
        values.add(key)
    return sorted(values)


Tags = Annotated[list[str], AfterValidator(normalize)]


class Body(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False
    )


class Signup(Body):
    city: City
    diet: Diet
    allergens: Tags
    budget: Positive | None = None


class Profile(Signup):
    expected_revision: int = Field(ge=1)
    address: str = Field(min_length=1, max_length=500)
    location_source: Literal["demo", "manual"] = "demo"
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    allergens_acknowledged: bool = False

    @model_validator(mode="after")
    def validate_location(self):
        if not self.allergens and not self.allergens_acknowledged:
            raise ValueError("Acknowledge empty exclusions")
        if self.location_source == "manual" and (self.lat is None or self.lng is None):
            raise ValueError("Missing coordinates")
        return self


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cursor: str | None = Field(None, max_length=512)
    limit: int = Field(20, ge=1, le=100)


class Filters(Page):
    query: str = Field("", max_length=120)
    cuisine: str = Field("", max_length=80)
    course: Literal["", "sweet", "snack", "meal", "light"] = ""
    veg_only: bool = False
    min_rating: Rating = 0
    min_dish_rating: Rating = 0
    min_spice: Spice = 0
    max_spice: Spice = 5
    max_price: Positive | None = None
    max_eta_minutes: Positive | None = None
    exclude_allergens: Tags = []

    @model_validator(mode="after")
    def bounds(self):
        if self.min_spice > self.max_spice:
            raise ValueError("Invalid spice range")
        return self


class MenuFilters(Filters):
    limit: int = Field(25, ge=1, le=100)


class Constraints(Body):
    diet: Diet | None = None
    exclude_allergens: Tags = []
    max_total: Positive | None = None
    max_eta_minutes: Positive | None = None
    min_spice: Spice = 0
    max_spice: Spice = 5


class Command(Body):
    request_id: ID | None = None


class Versioned(Command):
    expected_version: int | None = Field(None, ge=0)


class ExtraItem(Body):
    dish_id: Dish
    quantity: int = Field(1, ge=1, le=99)


class Edit(Versioned):
    operation: Literal[
        "add", "set", "swap", "remove", "clear", "replace_restaurant"
    ] = "add"
    dish_id: Dish | None = None
    replacement_dish_id: Dish | None = None
    quantity: int | None = Field(None, ge=1, le=99)
    constraints: Constraints | None = None
    offer_id: ID | None = None
    additional_items: list[ExtraItem] = Field(
        [],
        max_length=24,
        description="More dishes from the same restaurant, added with dish_id as one all-or-nothing change.",
    )

    @model_validator(mode="after")
    def shape(self):
        op = self.operation
        if self.additional_items and op not in ("add", "replace_restaurant"):
            raise ValueError("Unexpected additional items")
        if (op == "clear") != (self.dish_id is None) or (op == "swap") != (
            self.replacement_dish_id is not None
        ):
            raise ValueError("Incorrect item fields")
        if op in ("set", "replace_restaurant") and self.quantity is None:
            raise ValueError("Quantity required")
        if op in ("clear", "remove", "swap") and self.quantity is not None:
            raise ValueError("Unexpected quantity")
        if op in ("remove", "clear") and (self.constraints or self.offer_id):
            raise ValueError("Unexpected constraints")
        if op == "replace_restaurant" and not self.offer_id:
            raise ValueError("Offer required")
        return self


class Confirm(Command):
    confirmation_id: ID


class History(Page):
    order_id: ID | None = None
