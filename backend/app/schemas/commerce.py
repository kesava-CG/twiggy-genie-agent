"""Request and response bodies for the commerce API."""

from typing import Literal

from pydantic import BaseModel, EmailStr, Field

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=80)
    diet: Diet
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1, max_length=40)
    budget: int | None = Field(default=None, ge=0)
    address: str | None = Field(default=None, max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    token: str


class EvalTokenRequest(BaseModel):
    diet: Diet
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1, max_length=40)
    budget: int | None = Field(default=None, ge=0)


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    diet: Diet | None = None
    allergens: list[str] | None = None
    city: str | None = Field(default=None, min_length=1, max_length=40)
    budget: int | None = Field(default=None, ge=0)
    address: str | None = Field(default=None, max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class ProfileResponse(BaseModel):
    user_id: str
    email: str | None
    display_name: str | None
    diet: Diet
    allergens: list[str]
    city: str
    budget: int | None
    address: str | None
    lat: float | None
    lng: float | None


class RestaurantResponse(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    eta_minutes: int


class DishResponse(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class CartItemWrite(BaseModel):
    dish_id: str = Field(pattern=r"^D\d{4}$")
    quantity: int = Field(gt=0, le=20)


class CartItemQuantity(BaseModel):
    quantity: int = Field(gt=0, le=20)


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class CartResponse(BaseModel):
    restaurant_id: str | None
    items: list[CartLine]
    total: int


class PreviewRequest(BaseModel):
    reconfirm: bool = False


class PreviewResponse(BaseModel):
    confirmation_id: str | None
    kind: str | None
    total: int
    requires_reconfirmation: bool
    restaurant_id: str
    eta_minutes: int
    items: list[CartLine]


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=36)


class OrderItemResponse(BaseModel):
    dish_id: str
    dish_name: str
    unit_price: int
    quantity: int


class OrderResponse(BaseModel):
    id: str
    restaurant_id: str
    status: str
    total: int
    address: str | None
    eta_minutes: int
    items: list[OrderItemResponse]
