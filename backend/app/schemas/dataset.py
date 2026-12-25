"""Validation schemas for the seed dataset. Dataset ids are kept exactly as given."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

KNOWN_ALLERGENS = frozenset(
    {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
)


class RestaurantRecord(BaseModel):
    id: str = Field(pattern=r"^R\d{3}$")
    name: str = Field(min_length=1)
    city: str = Field(min_length=1)
    cuisine: str = Field(min_length=1)
    description: str
    lat: float
    lng: float
    rating: float = Field(ge=0, le=5)
    open_hours: str = Field(min_length=1)
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class DishRecord(BaseModel):
    id: str = Field(pattern=r"^D\d{4}$")
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    name: str = Field(min_length=1)
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    # The dataset README says 1 to 5. The files also contain 0.
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str]
    price: int = Field(ge=0)
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0, le=5)

    @field_validator("allergens")
    @classmethod
    def allergens_must_be_known(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - KNOWN_ALLERGENS)
        if unknown:
            raise ValueError(f"Unknown allergens: {', '.join(unknown)}")
        return value
