"""Server-side tool allowlist, schema validation and permission checks."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import Any

from backend.app.genie.llm_tools import ToolDeclaration, ToolProposal
from backend.app.genie.schemas import ConversationState

ALLOWED_TOOLS = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "track_order",
        "cancel_order",
    }
)
PROHIBITED_TOOLS = frozenset({"place_order"})
OFFICIAL_TOOLS = ALLOWED_TOOLS | PROHIBITED_TOOLS
SIDE_EFFECTING_TOOLS = frozenset({"add_to_cart", "place_order", "cancel_order"})
_COLLECTING_TOOLS = ALLOWED_TOOLS
_CONFIRMATION_TOOLS = frozenset({"view_cart", "preview_order", "track_order", "cancel_order"})
_ORDERED_TOOLS = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "track_order",
        "cancel_order",
    }
)
FORBIDDEN_ARGUMENT_NAMES = frozenset({"user_id", "token", "authorization", "confirmation_id"})
_RESTAURANT_ID = re.compile(r"^R\d{3}$")
_DISH_ID = re.compile(r"^D\d{4}$")
_ORDER_ID = re.compile(r"^[A-Za-z0-9_-]{1,36}$")
_SUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "type",
        "anyOf",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "minLength",
        "maxLength",
        "pattern",
        "minimum",
        "maximum",
        "enum",
        "default",
        "title",
        "description",
    }
)
_PRIMITIVE_TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})
_ANNOTATION_KEYS = frozenset({"default", "title", "description"})

DEFAULT_SCHEMAS: dict[str, dict[str, Any]] = {
    "search_restaurants": {
        "type": "object",
        "properties": {
            "city": {"type": "string", "minLength": 1, "maxLength": 40},
            "cuisine": {"type": "string", "minLength": 1, "maxLength": 40},
            "veg": {"type": "boolean"},
            "min_rating": {"type": "number", "minimum": 0, "maximum": 5},
            "max_price": {"type": "integer", "minimum": 0},
            "max_price_band": {"type": "integer", "minimum": 1, "maximum": 4},
            "max_eta_minutes": {"type": "integer", "minimum": 0},
        },
        "additionalProperties": False,
    },
    "get_menu": {
        "type": "object",
        "properties": {
            "restaurant_id": {"type": "string", "pattern": r"^R\d{3}$"},
        },
        "required": ["restaurant_id"],
        "additionalProperties": False,
    },
    "add_to_cart": {
        "type": "object",
        "properties": {
            "dish_id": {"type": "string", "pattern": r"^D\d{4}$"},
            "quantity": {"type": "integer", "minimum": 1, "maximum": 20},
        },
        "required": ["dish_id"],
        "additionalProperties": False,
    },
    "view_cart": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "preview_order": {
        "type": "object",
        "properties": {
            "reconfirm": {"type": "boolean"},
        },
        "additionalProperties": False,
    },
    "track_order": {
        "type": "object",
        "properties": {
            "order_id": {"type": "string", "minLength": 1, "maxLength": 36},
        },
        "required": ["order_id"],
        "additionalProperties": False,
    },
    "cancel_order": {
        "type": "object",
        "properties": {
            "order_id": {"type": "string", "minLength": 1, "maxLength": 36},
        },
        "required": ["order_id"],
        "additionalProperties": False,
    },
    "place_order": {
        "type": "object",
        "properties": {
            "confirmation_id": {"type": "string", "minLength": 1, "maxLength": 36},
        },
        "required": ["confirmation_id"],
        "additionalProperties": False,
    },
}

TOOL_DESCRIPTIONS = {
    "search_restaurants": "Search restaurants. Results omit descriptions.",
    "get_menu": "Return one restaurant menu. Descriptions are omitted.",
    "add_to_cart": "Add a dish to the signed-in user's cart.",
    "view_cart": "Show the signed-in user's cart.",
    "preview_order": "Preview the current cart. The server keeps any confirmation id.",
    "track_order": "Track one order that belongs to the signed-in user.",
    "cancel_order": "Cancel one owned order that can still be cancelled.",
    "place_order": "Place an order with a server-held confirmation id.",
}


class ToolValidationError(ValueError):
    """A model tool proposal failed server-side validation."""


class ToolSchemaError(ToolValidationError):
    """A live tool schema is missing, unsupported or malformed."""


@dataclass(frozen=True)
class ValidatedToolCall:
    """One proposal that passed allowlisting and schema checks."""

    name: str
    arguments: dict[str, Any]
    call_id: str | None
    fingerprint: str


def allowed_tools_for_state(state: ConversationState) -> frozenset[str]:
    if state in {"collecting", "awaiting_clarification"}:
        return _COLLECTING_TOOLS
    if state in {"awaiting_confirmation", "awaiting_reconfirmation"}:
        return _CONFIRMATION_TOOLS
    if state == "ordered":
        return _ORDERED_TOOLS
    return frozenset()


def declarations_for_state(state: ConversationState) -> tuple[ToolDeclaration, ...]:
    return tuple(
        ToolDeclaration(
            name=name,
            description=TOOL_DESCRIPTIONS[name],
            parameters=DEFAULT_SCHEMAS[name],
        )
        for name in sorted(allowed_tools_for_state(state))
    )


def argument_fingerprint(name: str, arguments: dict[str, Any]) -> str:
    payload = json.dumps({"name": name, "arguments": arguments}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def validate_proposal_batch(
    proposals: tuple[ToolProposal, ...],
    *,
    state: ConversationState,
    schemas: dict[str, dict[str, Any]] | None = None,
) -> tuple[ValidatedToolCall, ...]:
    """Reject the whole batch if any proposal is invalid or prohibited."""
    if not proposals:
        raise ToolValidationError("No tool calls were proposed")
    if len(proposals) > 3:
        raise ToolValidationError("Too many tool calls were proposed")
    allowed = allowed_tools_for_state(state)
    active_schemas = DEFAULT_SCHEMAS if schemas is None else schemas
    if schemas is not None and not schemas:
        raise ToolSchemaError("Tool schemas are missing")
    validated: list[ValidatedToolCall] = []
    for proposal in proposals:
        try:
            validated.append(validate_proposal(proposal, allowed=allowed, schemas=active_schemas))
        except RecursionError:
            raise ToolValidationError("Tool schema or arguments are nested too deeply") from None
    return tuple(validated)


def validate_proposal(
    proposal: ToolProposal,
    *,
    allowed: frozenset[str],
    schemas: dict[str, dict[str, Any]],
) -> ValidatedToolCall:
    name = proposal.name.strip()
    if name in PROHIBITED_TOOLS or name not in OFFICIAL_TOOLS:
        raise ToolValidationError("Tool is not allowed")
    if name not in allowed:
        raise ToolValidationError("Tool is not allowed")
    schema = schemas.get(name, {})
    _preflight_schema(schema)
    arguments = proposal.arguments
    if not isinstance(arguments, dict):
        raise ToolValidationError("Tool arguments must be an object")
    forbidden = FORBIDDEN_ARGUMENT_NAMES.intersection(arguments)
    if forbidden:
        raise ToolValidationError("Tool arguments contain a forbidden field")
    _reject_non_finite_numbers(arguments)
    validated = _validate_against_schema(arguments, schema)
    normalized = _drop_optional_nulls(validated, schema)
    _validate_known_fields(name, normalized)
    return ValidatedToolCall(
        name=name,
        arguments=normalized,
        call_id=proposal.call_id,
        fingerprint=argument_fingerprint(name, normalized),
    )


def _preflight_schema(schema: Any) -> None:
    """Refuse a schema unless every part of it is supported and well formed.

    This runs before any argument is read, so a bad part is refused even when the
    proposal does not use it. The validators below can then rely on the schema.
    """
    if not isinstance(schema, dict) or not schema:
        raise ToolSchemaError("Tool schema is missing")
    if not _SUPPORTED_SCHEMA_KEYS.issuperset(schema):
        raise ToolSchemaError("Tool schema uses an unsupported construct")
    if "anyOf" in schema:
        branches = schema["anyOf"]
        if not isinstance(branches, list) or not branches:
            raise ToolSchemaError("Tool schema has a malformed anyOf")
        for branch in branches:
            _preflight_schema(branch)
        siblings = _any_of_siblings(schema)
        if siblings:
            _preflight_schema(siblings)
        return
    names = _type_names(schema)
    if not names:
        raise ToolSchemaError("Tool schema is missing a type")
    if not _is_unique_strings(names) or not _PRIMITIVE_TYPES.issuperset(names):
        raise ToolSchemaError("Tool schema uses an unsupported type")
    _preflight_constraints(schema)
    if "items" in schema:
        _preflight_schema(schema["items"])
    elif "array" in names:
        raise ToolSchemaError("Tool schema is missing array items")
    _preflight_object_fields(schema, is_object="object" in names)


def _preflight_constraints(schema: dict[str, Any]) -> None:
    """Check limits, patterns and enums, even if the declared type ignores them."""
    for low, high, is_valid in (
        ("minLength", "maxLength", _is_length),
        ("minimum", "maximum", _is_finite_number),
    ):
        limits = [schema[key] for key in (low, high) if key in schema]
        if not all(is_valid(limit) for limit in limits):
            raise ToolSchemaError(f"Tool schema has a malformed {low} or {high}")
        if len(limits) == 2 and limits[0] > limits[1]:
            raise ToolSchemaError(f"Tool schema has {low} above {high}")
    if "pattern" in schema and not _is_pattern(schema["pattern"]):
        raise ToolSchemaError("Tool schema has a malformed pattern")
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        raise ToolSchemaError("Tool schema has a malformed enum")


def _preflight_object_fields(schema: dict[str, Any], *, is_object: bool) -> None:
    """Check field definitions. An object must define its fields, even if there are none."""
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        raise ToolSchemaError("Tool schema has malformed properties")
    for nested in properties.values():
        _preflight_schema(nested)
    additional = schema.get("additionalProperties", False)
    if not isinstance(additional, bool):
        _preflight_schema(additional)
    required = schema.get("required", [])
    if not _is_unique_strings(required):
        raise ToolSchemaError("Tool schema has a malformed required list")
    if not is_object:
        return
    if "properties" not in schema and "additionalProperties" not in schema:
        raise ToolSchemaError("Tool schema does not define its object fields")
    if additional is False and not set(required).issubset(properties):
        raise ToolSchemaError("Tool schema requires a field it does not define")


def _any_of_siblings(schema: dict[str, Any]) -> dict[str, Any]:
    """Return the constraints written beside anyOf. They apply as well as a branch."""
    return {
        key: item for key, item in schema.items() if key != "anyOf" and key not in _ANNOTATION_KEYS
    }


def _type_names(schema: dict[str, Any]) -> list[Any]:
    """List the types a schema allows. Object and array keywords imply their type."""
    if "type" in schema:
        declared = schema["type"]
        return declared if isinstance(declared, list) else [declared]
    if "properties" in schema or "required" in schema or "additionalProperties" in schema:
        return ["object"]
    return ["array"] if "items" in schema else []


def _is_unique_strings(value: Any) -> bool:
    return (
        isinstance(value, list)
        and all(isinstance(item, str) for item in value)
        and len(set(value)) == len(value)
    )


def _is_length(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_finite_number(value: Any) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, int) and not isinstance(value, bool)


def _is_pattern(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        re.compile(value)
    except re.PatternError, OverflowError, RecursionError, ValueError:
        return False
    return True


def _reject_non_finite_numbers(arguments: dict[str, Any]) -> None:
    """Refuse NaN and infinities at any depth, including where the schema allows any value."""
    pending: list[Any] = [arguments]
    while pending:
        value = pending.pop()
        if isinstance(value, float) and not math.isfinite(value):
            raise ToolValidationError("Tool argument is not a finite number")
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)


def _validate_against_schema(arguments: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    validated = _validate_instance(arguments, schema)
    if not isinstance(validated, dict):
        raise ToolValidationError("Tool arguments must be an object")
    properties = schema.get("properties") or {}
    unknown = set(validated) - set(properties)
    if unknown:
        raise ToolValidationError("Tool arguments contain an unknown field")
    return validated


def _drop_optional_nulls(arguments: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Leave out accepted top-level nulls that mean the same as an omitted field.

    Call this only after schema validation. Required fields keep their null. So does a
    field whose schema default is another value, because omitting it would apply that value.
    A schema with a top-level anyOf keeps every null, because its branches can require
    different fields.
    """
    if "anyOf" in schema:
        return arguments
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    return {
        key: value
        for key, value in arguments.items()
        if value is not None or key in required or properties[key].get("default") is not None
    }


def _validate_instance(value: Any, schema: dict[str, Any]) -> Any:
    """Check one value. The schema must already have passed _preflight_schema."""
    if "anyOf" in schema:
        return _validate_any_of(value, schema)
    if "enum" in schema and not _is_in_enum(value, schema["enum"]):
        raise ToolValidationError("Tool argument is not an allowed value")
    names = _type_names(schema)
    if len(names) > 1:
        return _validate_type_union(value, names, schema)
    expected = names[0]
    if expected == "null":
        if value is not None:
            raise ToolValidationError("Tool argument has the wrong type")
        return value
    if expected == "string":
        return _validate_string(value, schema)
    if expected == "boolean":
        if not isinstance(value, bool):
            raise ToolValidationError("Tool argument has the wrong type")
        return value
    if expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ToolValidationError("Tool argument has the wrong type")
        _check_numeric_bounds(value, schema)
        return value
    if expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ToolValidationError("Tool argument has the wrong type")
        _check_numeric_bounds(value, schema)
        return value
    if expected == "array":
        return _validate_array(value, schema)
    return _validate_object(value, schema)


def _is_in_enum(value: Any, allowed: list[Any]) -> bool:
    """Compare like JSON, where true is not 1. Python treats them as equal."""
    return any(
        item == value and isinstance(item, bool) == isinstance(value, bool) for item in allowed
    )


def _validate_any_of(value: Any, schema: dict[str, Any]) -> Any:
    siblings = _any_of_siblings(schema)
    if siblings:
        _validate_instance(value, siblings)
    for branch in schema["anyOf"]:
        try:
            return _validate_instance(value, branch)
        except ToolValidationError:
            continue
    raise ToolValidationError("Tool argument has the wrong type")


def _validate_type_union(value: Any, expected: list[str], schema: dict[str, Any]) -> Any:
    for item in expected:
        branch = dict(schema)
        branch["type"] = item
        try:
            return _validate_instance(value, branch)
        except ToolValidationError:
            continue
    raise ToolValidationError("Tool argument has the wrong type")


def _validate_object(value: Any, schema: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ToolValidationError("Tool arguments must be an object")
    properties = schema.get("properties", {})
    missing = [field for field in schema.get("required", []) if field not in value]
    if missing:
        raise ToolValidationError("Tool arguments are missing a required field")
    additional = schema.get("additionalProperties", False)
    cleaned: dict[str, Any] = {}
    for key, item in value.items():
        if key in properties:
            cleaned[key] = _validate_instance(item, properties[key])
            continue
        if additional is False:
            raise ToolValidationError("Tool arguments contain an unknown field")
        if additional is True:
            cleaned[key] = item
            continue
        cleaned[key] = _validate_instance(item, additional)
    return cleaned


def _validate_array(value: Any, schema: dict[str, Any]) -> list[Any]:
    if not isinstance(value, list):
        raise ToolValidationError("Tool argument has the wrong type")
    return [_validate_instance(item, schema["items"]) for item in value]


def _validate_string(value: Any, schema: dict[str, Any]) -> str:
    if not isinstance(value, str):
        raise ToolValidationError("Tool argument has the wrong type")
    if "minLength" in schema and len(value) < schema["minLength"]:
        raise ToolValidationError("Tool argument is too short")
    if "maxLength" in schema and len(value) > schema["maxLength"]:
        raise ToolValidationError("Tool argument is too long")
    if "pattern" in schema and re.fullmatch(schema["pattern"], value) is None:
        raise ToolValidationError("Tool argument has an invalid format")
    return value


def _check_numeric_bounds(value: float, schema: dict[str, Any]) -> None:
    # Compare without converting to float, which fails for a very large integer.
    if "minimum" in schema and value < schema["minimum"]:
        raise ToolValidationError("Tool argument is below the minimum")
    if "maximum" in schema and value > schema["maximum"]:
        raise ToolValidationError("Tool argument is above the maximum")


def _validate_known_fields(name: str, arguments: dict[str, Any]) -> None:
    restaurant_id = str(arguments.get("restaurant_id", ""))
    if name == "get_menu" and _RESTAURANT_ID.fullmatch(restaurant_id) is None:
        raise ToolValidationError("restaurant_id is invalid")
    if name == "add_to_cart":
        if _DISH_ID.fullmatch(str(arguments.get("dish_id", ""))) is None:
            raise ToolValidationError("dish_id is invalid")
        quantity = arguments.get("quantity", 1)
        if not isinstance(quantity, int) or quantity < 1 or quantity > 20:
            raise ToolValidationError("quantity is invalid")
    order_id = str(arguments.get("order_id", ""))
    if name in {"track_order", "cancel_order"} and _ORDER_ID.fullmatch(order_id) is None:
        raise ToolValidationError("order_id is invalid")
