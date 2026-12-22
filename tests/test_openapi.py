import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate

from app.api.openapi import ERROR_CODES
from app.main import app

APP_DIR = Path(__file__).resolve().parent.parent / "app"
EXCEPTION_TAXONOMY = APP_DIR / "core" / "errors.py"
CODE_PATTERNS = (
    re.compile(r'\bcode="([a-z_]+)"'),
    re.compile(r'\bcode\s*=\s*"([a-z_]+)"'),
    re.compile(r'"code"\s*:\s*"([a-z_]+)"'),
)

EXAMPLES_REQUIRED = (
    "TokenPair",
    "UserRead",
    "UserShort",
    "CoupleRead",
    "CoupleMemberRead",
    "CoupleQuestionnaire",
    "CoupleMemberQuestionnaire",
    "SelfQuestionnaire",
    "QuestionnaireCustomItem",
    "InvitationRead",
    "InvitationPreview",
    "InvitationAcceptResponse",
    "GoogleAuthorizeUrl",
    "GoogleConnectionRead",
    "GoogleCalendarRead",
    "CalendarLinkRequest",
    "CalendarLink",
    "EventDateTime",
    "EventReminders",
    "EventCreate",
    "EventUpdate",
    "EventRead",
    "NoteCreate",
    "NoteUpdate",
    "NoteRead",
    "ErrorResponse",
    "ValidationErrorResponse",
)


@pytest.fixture(scope="module")
def spec() -> dict:
    return app.openapi()


def operations(spec: dict):
    for path, path_item in spec["paths"].items():
        for method, operation in path_item.items():
            if isinstance(operation, dict):
                yield path, method, operation


def test_info_is_described(spec):
    info = spec["info"]
    assert info["title"]
    assert info["version"]
    assert "Google Calendar" in info["description"]
    assert "кодов ошибок" in info["description"]


def test_root_tags_match_operations(spec):
    declared = {tag["name"] for tag in spec.get("tags", [])}
    assert declared == {
        "auth",
        "users",
        "couples",
        "invitations",
        "google",
        "calendar",
        "notes",
        "service",
        "wishlists",
        "notifications",
        "activity",
        "search",
    }

    used = {tag for _, _, operation in operations(spec) for tag in operation.get("tags", [])}
    assert used <= declared

    for tag in spec["tags"]:
        assert tag["description"]


def test_every_operation_is_described(spec):
    for path, method, operation in operations(spec):
        where = f"{method.upper()} {path}"
        assert operation.get("summary"), f"{where} без summary"
        assert len(operation["summary"]) > 10, f"{where}: summary слишком короткий"
        description = operation.get("description")
        assert description, f"{where} без description"
        assert len(description) > 40, f"{where}: description слишком короткий"


def test_secured_operations_document_unauthorized(spec):
    for path, method, operation in operations(spec):
        if not operation.get("security"):
            continue
        where = f"{method.upper()} {path}"
        assert "401" in operation["responses"], f"{where} не описывает 401"


def test_validation_errors_use_our_schema(spec):
    for path, method, operation in operations(spec):
        response = operation["responses"].get("422")
        if response is None:
            continue
        where = f"{method.upper()} {path}"
        ref = response["content"]["application/json"]["schema"]["$ref"]
        assert ref == "#/components/schemas/ValidationErrorResponse", f"{where} описывает 422 не своей схемой"


def test_domain_errors_use_error_response(spec):
    for path, method, operation in operations(spec):
        for status, response in operation["responses"].items():
            if not status.startswith(("4", "5")) or status == "422":
                continue
            where = f"{method.upper()} {path} {status}"
            ref = response["content"]["application/json"]["schema"]["$ref"]
            assert ref == "#/components/schemas/ErrorResponse", f"{where} описывает ошибку не своей схемой"
            assert response.get("description"), f"{where} без описания"


def test_framework_validation_schemas_removed(spec):
    schemas = spec["components"]["schemas"]
    assert "HTTPValidationError" not in schemas
    assert "ValidationError" not in schemas
    assert "ValidationErrorResponse" in schemas


def test_all_properties_are_described(spec):
    for name, schema in spec["components"]["schemas"].items():
        for field, meta in (schema.get("properties") or {}).items():
            assert meta.get("description"), f"{name}.{field} без описания"


def test_key_schemas_have_examples(spec):
    for name in EXAMPLES_REQUIRED:
        schema = spec["components"]["schemas"][name]
        assert schema.get("examples") or schema.get("example"), f"{name} без примеров"


def test_self_questionnaire_documents_split_taste_fields(spec):
    schemas = spec["components"]["schemas"]
    properties = schemas["SelfQuestionnaireTasteAndPreferences"]["properties"]
    assert {
        "favorite_sweets",
        "favorite_fruits_and_berries",
        "favorite_color",
        "favorite_smell",
        "favorite_flowers",
        "favorite_movies",
        "favorite_series",
        "favorite_singer_and_band",
        "favorite_song",
        "shoe_size",
        "clothing_size",
    } <= properties.keys()
    assert {
        "favorite_color_smell_flowers", "favorite_movies_series", "favorite_music", "clothing_sizes"
    }.isdisjoint(properties)


@pytest.mark.parametrize(
    ("name", "sections"),
    [
        (
            "CoupleQuestionnaire",
            {
                "meeting_and_history": {"how_we_met", "nicknames", "turning_point"},
                "being_a_couple": {"definition_of_being_a_couple"},
                "communication_and_conflicts": {"conflict_rules", "topics_to_avoid", "stop_signal"},
                "romance_and_intimacy": {"romance_examples", "traditions"},
                "custom_questions": None,
            },
        ),
        (
            "CoupleMemberQuestionnaire",
            {
                "meeting_and_history": {"first_impression"},
                "being_a_couple": {
                    "what_i_value_in_relationship",
                    "my_understanding_of_good_relationship",
                },
                "romance_and_intimacy": {"my_ideal_evening", "what_i_consider_care_in_couple"},
            },
        ),
    ],
)
def test_couple_questionnaires_document_sections(spec, name, sections):
    schemas = spec["components"]["schemas"]
    properties = schemas[name]["properties"]
    assert properties.keys() == sections.keys()
    assert schemas[name]["additionalProperties"] is False
    for section, answers in sections.items():
        if answers is None:
            assert properties[section]["items"]["$ref"] == (
                "#/components/schemas/CoupleQuestionnaireCustomItem"
            )
        else:
            section_schema = properties[section]["$ref"].rsplit("/", 1)[-1]
            assert schemas[section_schema]["properties"].keys() == answers
            assert schemas[section_schema]["additionalProperties"] is False


def test_personal_couple_questionnaire_version_is_documented(spec):
    schemas = spec["components"]["schemas"]
    field = "couple_questionnaire_version"
    for name in ("UserRead", "CoupleRead", "UserUpdate"):
        assert field in schemas[name]["properties"]
    validator = Draft202012Validator(
        {"$ref": "#/components/schemas/UserUpdate", "components": spec["components"]}
    )
    assert not validator.is_valid({"couple_questionnaire": None})
    assert not validator.is_valid({"couple_questionnaire": None, field: None})
    assert validator.is_valid({"couple_questionnaire": None, field: "a" * 64})
    assert validator.is_valid({"display_name": "Ann"})
    responses = spec["paths"]["/api/v1/users/me"]["patch"]["responses"]
    assert "couple_questionnaire_version_mismatch" in responses["409"]["description"]


@pytest.mark.parametrize("name", ["EventCreate", "EventRead", "ErrorResponse"])
def test_examples_are_json_serializable(spec, name):
    json.dumps(spec["components"]["schemas"][name]["examples"], ensure_ascii=False)


def test_error_codes_are_exposed(spec):
    exposed = spec["components"]["schemas"]["ErrorResponse"]["x-error-codes"]
    assert exposed == sorted(ERROR_CODES)


def test_documented_error_codes_match_the_source():
    found: set[str] = set()
    for file in APP_DIR.rglob("*.py"):
        if file == EXCEPTION_TAXONOMY:
            continue
        text = file.read_text(encoding="utf-8")
        for pattern in CODE_PATTERNS:
            found.update(pattern.findall(text))

    image_service = APP_DIR / "services" / "image_service.py"
    suffixes = re.findall(r'\bcode=f"\{kind\}(_[a-z_]+)"', image_service.read_text(encoding="utf-8"))
    found.update(f"{kind}{suffix}" for kind in ("avatar", "wishlist_photo") for suffix in suffixes)

    assert found, "не найдено ни одного кода ошибки — сломался парсер"

    documented = set(ERROR_CODES)
    assert not found - documented, f"коды в коде без документации: {sorted(found - documented)}"
    assert not documented - found, f"документация обещает несуществующие коды: {sorted(documented - found)}"
    assert len(found) == len(documented)


def test_description_mentions_every_error_code(spec):
    description = spec["info"]["description"]
    for code in ERROR_CODES:
        assert f"`{code}`" in description, f"{code} не упомянут в описании API"


def test_spec_is_valid_openapi(spec):
    validate(spec)


def test_google_callback_is_hidden(spec):
    assert "/api/v1/google/callback" not in spec["paths"]


def test_security_scheme_is_described(spec):
    scheme = spec["components"]["securitySchemes"]["BearerAuth"]
    assert scheme["type"] == "http"
    assert scheme["scheme"] == "bearer"
    assert scheme["bearerFormat"] == "JWT"
    assert scheme["description"]


def test_every_parameter_is_described(spec):
    for path, method, operation in operations(spec):
        for parameter in operation.get("parameters", []):
            where = f"{method.upper()} {path} [{parameter['in']}:{parameter['name']}]"
            description = parameter.get("description") or parameter["schema"].get("description")
            assert description, f"{where} без описания"
            examples = parameter.get("example") or parameter["schema"].get("examples")
            assert examples, f"{where} без примера"


def test_every_request_body_is_described(spec):
    for path, method, operation in operations(spec):
        body = operation.get("requestBody")
        if body is None:
            continue
        where = f"{method.upper()} {path}"
        content = body["content"]
        if method == "post" and path in {"/api/v1/couple/wishlists/photos", "/api/v1/users/me/avatar"}:
            assert set(content) == {"multipart/form-data"}
            body_ref = content["multipart/form-data"]["schema"]["$ref"]
            multipart = spec["components"]["schemas"][body_ref.rsplit("/", 1)[-1]]
            assert multipart["required"] == ["file"]
            assert multipart["properties"]["file"]["format"] == "binary"
            continue
        assert "application/json" in content, f"{where} без application/json"
        assert content["application/json"].get("examples"), f"{where} без примеров тела"


async def test_openapi_json_endpoint_serves_patched_schema(client):
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    served = response.json()
    assert served["components"]["schemas"]["ErrorResponse"]["x-error-codes"]
    assert "HTTPValidationError" not in served["components"]["schemas"]


async def test_docs_are_available(client):
    response = await client.get("/docs")
    assert response.status_code == 200
    assert "swagger-ui" in response.text


@pytest.mark.parametrize(
    ("schema", "non_nullable", "nullable"),
    [
        ("FolderUpdate", ("title", "is_private", "is_wishlist", "allows_activities"), ("photo_url",)),
        (
            "CardUpdate",
            ("folder_id", "title", "currency", "status"),
            (
                "description", "photo_url", "link_url", "price_min", "price_max",
                "priority", "is_activity",
            ),
        ),
    ],
)
def test_wishlist_patch_schema_allows_omission_and_documents_nullable_fields(
    spec, schema, non_nullable, nullable
):
    validator = Draft202012Validator(
        {"$ref": f"#/components/schemas/{schema}", "components": spec["components"]}
    )
    assert validator.is_valid({})
    for field in non_nullable:
        assert not validator.is_valid({field: None})
        assert "default" not in spec["components"]["schemas"][schema]["properties"][field]
    for field in nullable:
        assert validator.is_valid({field: None})
