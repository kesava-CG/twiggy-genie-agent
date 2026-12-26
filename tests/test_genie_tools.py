import asyncio
import json

import pytest

from backend.app.deps import get_db
from backend.app.genie.llm_tools import ToolProposal
from backend.app.genie.mcp_client import OFFICIAL_TOOLS, GenieMcpClient
from backend.app.genie.tool_policy import (
    ALLOWED_TOOLS,
    PROHIBITED_TOOLS,
    ToolSchemaError,
    ToolValidationError,
    ValidatedToolCall,
    allowed_tools_for_state,
    argument_fingerprint,
    declarations_for_state,
    validate_proposal_batch,
)

_SUPPORTED_SCHEMA_KEYS = {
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
_TEXT = {"type": "string"}
_UNSUPPORTED_KEYWORDS = (
    {"oneOf": [{"type": "string"}]},
    {"allOf": [{"type": "string"}]},
    {"not": {"type": "integer"}},
    {"$ref": "#/$defs/note"},
    {"if": {"type": "string"}, "then": {"maxLength": 40}},
    {"patternProperties": {"^x": {"type": "string"}}},
    {"const": "mild"},
    {"exclusiveMinimum": 0},
    {"multipleOf": 1},
    {"uniqueItems": True},
    {"format": "email"},
)
# Each entry nests a schema, with a value that is valid when the nested schema is _TEXT.
_POSITIONS = {
    "field": (lambda schema: schema, "mild"),
    "any-of-branch": (lambda schema: {"anyOf": [_TEXT, schema]}, "mild"),
    "nested-any-of-branch": (
        lambda schema: {"anyOf": [_TEXT, {"anyOf": [_TEXT, schema]}]},
        "mild",
    ),
    "array-items": (lambda schema: {"type": "array", "items": schema}, ["mild"]),
    "object-field": (
        lambda schema: {"type": "object", "properties": {"label": schema}},
        {"label": "mild"},
    ),
    "additional-properties": (
        lambda schema: {"type": "object", "additionalProperties": schema},
        {"label": "mild"},
    ),
}
_NAN = float("nan")
_INFINITY = float("inf")
_LABELLED = {"type": "object", "properties": {"label": _TEXT}}
_MALFORMED_SCHEMAS = {
    "unknown-type": {"type": "weird"},
    "null-type": {"type": None, "properties": {}},
    "type-not-a-name": {"type": {"name": "string"}},
    "empty-type-list": {"type": []},
    "unknown-type-in-list": {"type": ["string", "weird"]},
    "repeated-type-in-list": {"type": ["string", "string"]},
    "empty-schema": {},
    "annotations-only": {"title": "Note", "description": "A short note"},
    "enum-without-type": {"enum": ["mild"]},
    "object-without-field-definitions": {"type": "object"},
    "array-without-items": {"type": "array"},
    "nullable-array-without-items": {"type": ["array", "null"]},
    "empty-items": {"type": "array", "items": {}},
    "items-list": {"type": "array", "items": [_TEXT]},
    "items-true": {"type": "array", "items": True},
    "empty-any-of": {"anyOf": []},
    "any-of-not-a-list": {"anyOf": _TEXT},
    "null-any-of": {"anyOf": None},
    "empty-any-of-branch": {"anyOf": [_TEXT, {}]},
    "any-of-branch-not-a-schema": {"anyOf": [_TEXT, "string"]},
    "any-of-with-incomplete-siblings": {"anyOf": [_TEXT], "maxLength": 4},
    "enum-string": {**_TEXT, "enum": "mild"},
    "enum-object": {**_TEXT, "enum": {"mild": 1}},
    "null-enum": {**_TEXT, "enum": None},
    "empty-enum": {**_TEXT, "enum": []},
    "properties-list": {"type": "object", "properties": []},
    "null-properties": {"type": "object", "properties": None},
    "property-not-a-schema": {"type": "object", "properties": {"label": "string"}},
    "required-string": {**_LABELLED, "required": "label"},
    "empty-required-string": {**_LABELLED, "required": ""},
    "null-required": {**_LABELLED, "required": None},
    "required-not-names": {**_LABELLED, "required": [1]},
    "repeated-required": {**_LABELLED, "required": ["label", "label"]},
    "undefined-required": {**_LABELLED, "required": ["other"]},
    "null-additional-properties": {**_LABELLED, "additionalProperties": None},
    "additional-properties-string": {**_LABELLED, "additionalProperties": "yes"},
    "reversed-lengths": {**_TEXT, "minLength": 5, "maxLength": 4},
    "reversed-bounds": {"type": "integer", "minimum": 5, "maximum": 4},
    "unclosed-pattern": {**_TEXT, "pattern": "("},
    "reversed-pattern-range": {**_TEXT, "pattern": "[z-a]"},
    "oversized-pattern-repeat": {**_TEXT, "pattern": "a{99999999999}"},
    "pattern-not-a-string": {**_TEXT, "pattern": 5},
    "null-pattern": {**_TEXT, "pattern": None},
    **{
        f"{keyword}-{limit!r}": {**_TEXT, keyword: limit}
        for keyword in ("minLength", "maxLength")
        for limit in (-1, True, 4.0, "4", None)
    },
    **{
        f"{keyword}-{limit!r}": {"type": "number", keyword: limit}
        for keyword in ("minimum", "maximum")
        for limit in ("4", True, None, _NAN, _INFINITY, -_INFINITY)
    },
}


def _register(client, email: str) -> str:
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "correct-horse",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 5000,
            "address": "12 MG Road",
            "lat": 12.9716,
            "lng": 77.5946,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["token"]


def _require_test_app(app):
    if get_db not in getattr(app, "dependency_overrides", {}):
        raise AssertionError("Stage 1 tests must use the guarded twiggy_test get_db override")
    return app


def _live_schemas(client, email: str) -> dict[str, dict]:
    token = _register(client, email)

    async def check():
        async with GenieMcpClient(token, app=_require_test_app(client.app)) as mcp_client:
            tools = await mcp_client.list_tools()
        return {tool.name: dict(tool.input_schema or {}) for tool in tools}

    return asyncio.run(check())


def _schema_keys(schema: object) -> set[str]:
    keys: set[str] = set()
    if not isinstance(schema, dict):
        return keys
    keys.update(schema)
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for nested in properties.values():
            keys.update(_schema_keys(nested))
    items = schema.get("items")
    if isinstance(items, dict):
        keys.update(_schema_keys(items))
    branches = schema.get("anyOf")
    if isinstance(branches, list):
        for branch in branches:
            keys.update(_schema_keys(branch))
    additional = schema.get("additionalProperties")
    if isinstance(additional, dict):
        keys.update(_schema_keys(additional))
    return keys


def _city_allows_null(schema: dict) -> bool:
    city = (schema.get("properties") or {}).get("city") or {}
    if city.get("type") == "null":
        return True
    branches = city.get("anyOf") or []
    return any(isinstance(branch, dict) and branch.get("type") == "null" for branch in branches)


def _validate_one(name: str, arguments: dict, schemas: dict[str, dict] | None) -> ValidatedToolCall:
    return validate_proposal_batch(
        (ToolProposal(name=name, arguments=arguments),),
        state="collecting",
        schemas=schemas,
    )[0]


def _view_cart_schema(properties: dict, **keywords) -> dict[str, dict]:
    """Publish a made-up schema for view_cart, which has no extra field checks."""
    return {"view_cart": {"type": "object", "properties": properties, **keywords}}


def test_m45_allowlist_excludes_order_placement_tools():
    assert ALLOWED_TOOLS == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "track_order",
        "cancel_order",
    }
    assert PROHIBITED_TOOLS == {"place_order"}
    assert allowed_tools_for_state("collecting") == ALLOWED_TOOLS
    assert {item.name for item in declarations_for_state("collecting")} == ALLOWED_TOOLS
    assert "place_order" not in {
        item.name for item in declarations_for_state("awaiting_confirmation")
    }
    assert allowed_tools_for_state("awaiting_confirmation") == {
        "view_cart",
        "preview_order",
        "track_order",
        "cancel_order",
    }


def test_valid_tool_proposal_is_accepted():
    validated = validate_proposal_batch(
        (ToolProposal(name="get_menu", arguments={"restaurant_id": "R001"}, call_id="c1"),),
        state="collecting",
    )
    assert validated[0].name == "get_menu"
    assert validated[0].arguments == {"restaurant_id": "R001"}
    assert validated[0].call_id == "c1"


def test_invalid_tool_name_and_prohibited_tools_are_rejected():
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="drop_table", arguments={}),),
            state="collecting",
        )
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="place_order", arguments={"confirmation_id": "abc"}),),
            state="collecting",
        )
    preview = validate_proposal_batch(
        (ToolProposal(name="preview_order", arguments={}),),
        state="collecting",
    )
    assert preview[0].arguments == {}
    cancel = validate_proposal_batch(
        (ToolProposal(name="cancel_order", arguments={"order_id": "order-1"}),),
        state="collecting",
    )
    assert cancel[0].arguments == {"order_id": "order-1"}


def test_invalid_arguments_and_forbidden_fields_are_rejected():
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="get_menu", arguments={"restaurant_id": "bad"}),),
            state="collecting",
        )
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="add_to_cart", arguments={"dish_id": "D0001", "quantity": 21}),),
            state="collecting",
        )
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="view_cart", arguments={"user_id": "someone"}),),
            state="collecting",
        )
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="search_restaurants", arguments={"token": "secret"}),),
            state="collecting",
        )
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (
                ToolProposal(
                    name="track_order",
                    arguments={"order_id": "ord-1", "authorization": "x"},
                ),
            ),
            state="collecting",
        )


def test_invalid_batch_is_rejected_before_any_execution():
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (
                ToolProposal(name="view_cart", arguments={}),
                ToolProposal(name="place_order", arguments={"confirmation_id": "abc"}),
            ),
            state="collecting",
        )


def test_live_mcp_schemas_are_supported_and_keep_official_names(client):
    schemas = _live_schemas(client, "schema-live@example.com")
    assert set(schemas) == OFFICIAL_TOOLS
    assert set(schemas) == ALLOWED_TOOLS | PROHIBITED_TOOLS
    for name, schema in schemas.items():
        assert schema, f"{name} returned an empty schema"
        unknown = _schema_keys(schema) - _SUPPORTED_SCHEMA_KEYS
        assert not unknown, f"{name} uses unsupported schema keys: {sorted(unknown)}"
    valid_calls = {
        "search_restaurants": {
            "city": "Bengaluru",
            "cuisine": "South Indian",
            "veg": True,
            "min_rating": 4.5,
            "max_price": 500,
            "max_price_band": 2,
            "max_eta_minutes": 45,
        },
        "get_menu": {"restaurant_id": "R001"},
        "add_to_cart": {"dish_id": "D0001", "quantity": 20},
        "view_cart": {},
        "preview_order": {"reconfirm": False},
        "track_order": {"order_id": "order-1"},
        "cancel_order": {"order_id": "order-1"},
    }
    assert set(valid_calls) == ALLOWED_TOOLS
    for name, arguments in valid_calls.items():
        # None selects the built-in schemas that are declared to Gemini.
        for active in (schemas, None):
            assert _validate_one(name, arguments, active).arguments == arguments


def test_live_schema_rejects_wrong_primitive_types_and_unknown_fields(client):
    schemas = _live_schemas(client, "schema-types@example.com")
    invalid_calls = (
        ToolProposal(name="search_restaurants", arguments={"city": 12}),
        ToolProposal(name="search_restaurants", arguments={"veg": "yes"}),
        ToolProposal(name="search_restaurants", arguments={"min_rating": "4.5"}),
        ToolProposal(name="search_restaurants", arguments={"veg": 1}),
        ToolProposal(name="search_restaurants", arguments={"veg": 0}),
        ToolProposal(name="search_restaurants", arguments={"min_rating": True}),
        ToolProposal(name="search_restaurants", arguments={"max_price": False}),
        ToolProposal(name="search_restaurants", arguments={"min_rating": _NAN}),
        ToolProposal(name="search_restaurants", arguments={"min_rating": _INFINITY}),
        ToolProposal(name="search_restaurants", arguments={"min_rating": -_INFINITY}),
        ToolProposal(name="search_restaurants", arguments={"max_price": _INFINITY}),
        # A valid JSON integer that is too large to convert to a float.
        ToolProposal(name="search_restaurants", arguments={"min_rating": 10**400}),
        ToolProposal(name="search_restaurants", arguments={"city": "Bengaluru", "mood": "hungry"}),
        ToolProposal(name="add_to_cart", arguments={"dish_id": "D0001", "quantity": True}),
        ToolProposal(name="add_to_cart", arguments={"dish_id": "D0001", "quantity": "2"}),
        ToolProposal(name="add_to_cart", arguments={"dish_id": 12, "quantity": 1}),
        ToolProposal(name="get_menu", arguments={"restaurant_id": 1}),
        ToolProposal(name="track_order", arguments={"order_id": 99}),
        ToolProposal(name="view_cart", arguments={"extra": True}),
    )
    for proposal in invalid_calls:
        with pytest.raises(ToolValidationError):
            validate_proposal_batch((proposal,), state="collecting", schemas=schemas)


def test_live_schema_handles_null_city_and_accepts_valid_optional_filters(client):
    schemas = _live_schemas(client, "schema-null@example.com")
    assert _city_allows_null(schemas["search_restaurants"])
    omitted = _validate_one("search_restaurants", {}, schemas)
    every_filter_null = dict.fromkeys(schemas["search_restaurants"]["properties"])
    for proposed in ({"city": None}, every_filter_null):
        original = dict(proposed)
        accepted = _validate_one("search_restaurants", proposed, schemas)
        assert accepted.arguments == omitted.arguments == {}
        assert accepted.fingerprint == omitted.fingerprint
        assert proposed == original
    filters = {"city": "Bengaluru", "veg": True, "min_rating": 4}
    accepted = _validate_one("search_restaurants", filters, schemas)
    assert json.dumps(accepted.arguments) == json.dumps(filters)


def test_null_removal_keeps_false_zero_and_other_filter_values(client):
    schemas = _live_schemas(client, "schema-falsy@example.com")
    kept = {"veg": False, "min_rating": 0.0, "max_price": 0, "max_price_band": 1}
    accepted = _validate_one("search_restaurants", {"city": None, **kept, "cuisine": None}, schemas)
    # Compare JSON text, because Python treats False, 0 and 0.0 as equal.
    assert json.dumps(accepted.arguments) == json.dumps(kept)
    assert accepted.fingerprint == argument_fingerprint("search_restaurants", kept)
    assert accepted.fingerprint != argument_fingerprint("search_restaurants", {})


def test_null_is_rejected_where_the_live_schema_does_not_allow_it(client):
    schemas = _live_schemas(client, "schema-not-nullable@example.com")
    for name, arguments in (
        ("add_to_cart", {"dish_id": None}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": None}),
        ("get_menu", {"restaurant_id": None}),
        ("track_order", {"order_id": None}),
        ("search_restaurants", {"mood": None}),
        ("view_cart", {"user_id": None}),
    ):
        with pytest.raises(ToolValidationError):
            _validate_one(name, arguments, schemas)


def test_null_is_kept_when_omitting_it_would_change_the_request():
    nullable = {"anyOf": [_TEXT, {"type": "null"}]}
    schemas = _view_cart_schema(
        {
            "optional_note": nullable,
            "required_note": nullable,
            "defaulted_note": {**nullable, "default": "mild"},
            "details": {"type": "object", "properties": {"note": nullable}},
        },
        required=["required_note"],
    )
    kept = {"required_note": None, "defaulted_note": None, "details": {"note": None}}
    accepted = _validate_one("view_cart", {"optional_note": None, **kept}, schemas)
    assert accepted.arguments == kept


def test_null_is_kept_when_a_top_level_branch_requires_the_field():
    nullable = {"anyOf": [_TEXT, {"type": "null"}]}
    fields = {"note": nullable, "other": nullable}
    schemas = _view_cart_schema(
        fields,
        anyOf=[
            {"properties": fields, "required": ["note"]},
            {"properties": fields, "required": ["other"]},
        ],
    )
    assert _validate_one("view_cart", {"note": None}, schemas).arguments == {"note": None}


def test_missing_and_unsupported_schemas_fail_closed():
    with pytest.raises(ToolSchemaError):
        validate_proposal_batch(
            (ToolProposal(name="view_cart", arguments={}),),
            state="collecting",
            schemas={},
        )
    with pytest.raises(ToolSchemaError):
        validate_proposal_batch(
            (ToolProposal(name="view_cart", arguments={}),),
            state="collecting",
            schemas={"get_menu": {"type": "object", "properties": {}}},
        )
    with pytest.raises(ToolSchemaError):
        validate_proposal_batch(
            (ToolProposal(name="view_cart", arguments={}),),
            state="collecting",
            schemas={
                "view_cart": {
                    "type": "object",
                    "properties": {},
                    "oneOf": [{"type": "object"}],
                }
            },
        )


@pytest.mark.parametrize("malformed", _MALFORMED_SCHEMAS.values(), ids=_MALFORMED_SCHEMAS)
def test_malformed_schemas_are_refused_at_every_depth(malformed):
    with pytest.raises(ToolSchemaError):
        _validate_one("view_cart", {}, {"view_cart": malformed})
    for nest, value in _POSITIONS.values():
        schemas = _view_cart_schema({"notes": nest(malformed)})
        # The schema is refused whether or not the request supplies the nested field.
        for arguments in ({"notes": value}, {}):
            with pytest.raises(ToolSchemaError):
                _validate_one("view_cart", arguments, schemas)


def test_schema_nested_too_deeply_is_refused():
    schema = _TEXT
    for _ in range(3000):
        schema = {"type": "array", "items": schema}
    # pytest takes minutes to format an escaped RecursionError this deep, so catch it here.
    try:
        _validate_one("view_cart", {}, _view_cart_schema({"notes": schema}))
        outcome = "accepted"
    except (ToolValidationError, RecursionError) as exc:
        outcome = str(exc)
    assert "nested too deeply" in outcome


def test_schema_is_checked_before_the_arguments():
    schemas = _view_cart_schema({"notes": {"type": "weird"}})
    for arguments in ({"user_id": "someone"}, {"other": 1}, {"notes": _NAN}, ["not an object"]):
        with pytest.raises(ToolSchemaError):
            _validate_one("view_cart", arguments, schemas)


@pytest.mark.parametrize(
    ("schema", "value"),
    [
        pytest.param({"type": "object", "properties": {}}, {}, id="empty-object"),
        pytest.param({"type": "object", "additionalProperties": False}, {}, id="closed-object"),
        pytest.param({**_LABELLED, "required": []}, {}, id="nothing-required"),
        pytest.param({"properties": {"label": _TEXT}}, {"label": "mild"}, id="implied-object"),
        pytest.param({"items": _TEXT}, ["mild"], id="implied-array"),
        pytest.param({"type": ["string", "null"]}, "mild", id="type-list"),
        pytest.param({"anyOf": [_TEXT], **_TEXT, "maxLength": 4}, "mild", id="any-of-siblings"),
        pytest.param({**_TEXT, "minLength": 0, "maxLength": 0}, "", id="zero-lengths"),
        pytest.param({**_TEXT, "pattern": r"^D\d{4}$"}, "D0001", id="pattern"),
        pytest.param({**_TEXT, "enum": ["mild", "hot"]}, "hot", id="enum"),
        pytest.param({"type": "number", "minimum": -1.5, "maximum": -1.5}, -1.5, id="equal-bounds"),
        pytest.param({"type": "number", "maximum": 10**400}, 10**399, id="very-large-integers"),
    ],
)
def test_well_formed_schemas_are_still_accepted(schema, value):
    accepted = _validate_one("view_cart", {"notes": value}, _view_cart_schema({"notes": schema}))
    assert accepted.arguments == {"notes": value}


@pytest.mark.parametrize(
    "number",
    [_NAN, _INFINITY, -_INFINITY],
    ids=["nan", "infinity", "negative-infinity"],
)
def test_non_finite_numbers_are_rejected_at_every_depth(number):
    numeric = {"type": "number"}
    for schema, value in (
        (numeric, number),
        ({**numeric, "minimum": 0, "maximum": 5}, number),
        ({"anyOf": [numeric, {"type": "null"}]}, number),
        ({"type": "array", "items": numeric}, [1, number]),
        ({"type": "object", "properties": {"score": numeric}}, {"score": number}),
        ({"type": "object", "additionalProperties": numeric}, {"score": number}),
        ({"type": "object", "additionalProperties": True}, {"scores": [1, {"best": number}]}),
    ):
        with pytest.raises(ToolValidationError, match="finite"):
            _validate_one("view_cart", {"field": value}, _view_cart_schema({"field": schema}))


def test_enum_does_not_confuse_booleans_with_numbers():
    for declared, allowed, value in (
        ("integer", [True], 1),
        ("integer", [False], 0),
        ("boolean", [1], True),
        ("boolean", [0], False),
    ):
        schemas = _view_cart_schema({"field": {"type": declared, "enum": allowed}})
        with pytest.raises(ToolValidationError, match="allowed value"):
            _validate_one("view_cart", {"field": value}, schemas)


@pytest.mark.parametrize(("nest", "value"), _POSITIONS.values(), ids=_POSITIONS)
def test_unsupported_keywords_fail_closed_at_every_depth(nest, value):
    supported = _view_cart_schema({"notes": nest(_TEXT)})
    assert _validate_one("view_cart", {"notes": value}, supported).arguments == {"notes": value}
    for keyword in _UNSUPPORTED_KEYWORDS:
        unsupported = _view_cart_schema({"notes": nest({**_TEXT, **keyword})})
        # The schema is refused whether or not the request supplies the nested field.
        for arguments in ({"notes": value}, {}):
            with pytest.raises(ToolSchemaError, match="unsupported construct"):
                _validate_one("view_cart", arguments, unsupported)


def test_nested_any_of_accepts_only_values_that_match_a_branch():
    inner = {"anyOf": [{"type": "string", "maxLength": 4}, {"type": "null"}]}
    notes = {"anyOf": [inner, {"type": "integer", "minimum": 1}]}
    schemas = _view_cart_schema({"notes": notes}, required=["notes"])
    for value in ("mild", None, 3):
        assert _validate_one("view_cart", {"notes": value}, schemas).arguments == {"notes": value}
    for value in ("spicy", 0, 2.5, True, ["mild"], {"notes": "mild"}):
        with pytest.raises(ToolValidationError, match="wrong type"):
            _validate_one("view_cart", {"notes": value}, schemas)


@pytest.mark.parametrize(
    ("declared", "value", "accepted"),
    [
        ("integer", 1, True),
        ("integer", True, False),
        ("integer", False, False),
        ("number", 1, True),
        ("number", 0.5, True),
        ("number", True, False),
        ("number", False, False),
        ("boolean", True, True),
        ("boolean", False, True),
        ("boolean", 1, False),
        ("boolean", 0, False),
    ],
)
def test_booleans_and_numbers_are_not_interchangeable(declared, value, accepted):
    schemas = _view_cart_schema({"field": {"type": declared}})
    if accepted:
        assert _validate_one("view_cart", {"field": value}, schemas).arguments["field"] is value
        return
    with pytest.raises(ToolValidationError, match="wrong type"):
        _validate_one("view_cart", {"field": value}, schemas)


def test_recursive_schema_supports_arrays_enum_and_additional_properties():
    schemas = {
        "view_cart": {
            "type": "object",
            "properties": {
                "notes": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["mild", "hot"]},
                },
                "meta": {
                    "type": "object",
                    "properties": {"label": {"type": "string", "minLength": 1}},
                    "additionalProperties": False,
                },
            },
            "required": ["notes"],
            "additionalProperties": False,
        }
    }
    accepted = validate_proposal_batch(
        (ToolProposal(name="view_cart", arguments={"notes": ["mild"], "meta": {"label": "ok"}}),),
        state="collecting",
        schemas=schemas,
    )
    assert accepted[0].arguments["notes"] == ["mild"]
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="view_cart", arguments={"notes": ["spicy"]}),),
            state="collecting",
            schemas=schemas,
        )
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="view_cart", arguments={"notes": "mild"}),),
            state="collecting",
            schemas=schemas,
        )
    with pytest.raises(ToolValidationError):
        validate_proposal_batch(
            (ToolProposal(name="view_cart", arguments={"notes": ["mild"], "extra": 1}),),
            state="collecting",
            schemas=schemas,
        )
    open_schema = {
        "view_cart": {
            "type": "object",
            "properties": {},
            "additionalProperties": True,
        }
    }
    with pytest.raises(ToolValidationError, match="unknown field"):
        validate_proposal_batch(
            (ToolProposal(name="view_cart", arguments={"extra": True}),),
            state="collecting",
            schemas=open_schema,
        )
