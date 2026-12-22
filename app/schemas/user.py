import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.schemas.questionnaire import CoupleMemberQuestionnaire, SelfQuestionnaire

COUPLE_QUESTIONNAIRE_VERSION_EXAMPLE = "a" * 64


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128, description="Текущий пароль.")
    new_password: str = Field(min_length=8, max_length=128, description="Новый пароль.")


class AvatarRead(BaseModel):
    avatar_url: str = Field(description="Ссылка на текущий загруженный аватар.")


class UserRead(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": "e9d4fbcc-a250-4b76-a2fc-4dd5fd442fde",
                    "email": "ann@example.com",
                    "display_name": "Ann",
                    "avatar_url": "https://cdn.example.com/avatars/ann.png",
                    "birthday": "1997-05-12",
                    "questionnaire": {
                        "taste_and_preferences": {"favorite_food": "Паста"},
                        "custom_questions": [],
                    },
                    "couple_questionnaire": {
                        "meeting_and_history": {"first_impression": "Показался очень спокойным"},
                    },
                    "couple_questionnaire_version": COUPLE_QUESTIONNAIRE_VERSION_EXAMPLE,
                    "legacy_couple_questionnaire": {},
                    "created_at": "2026-10-13T11:43:15.622104Z",
                }
            ]
        },
    )

    id: uuid.UUID = Field(description="Идентификатор пользователя.")
    email: EmailStr = Field(description="Email аккаунта, он же логин.")
    display_name: str = Field(description="Отображаемое имя.")
    avatar_url: str | None = Field(
        default=None,
        description="Ссылка на аватар или `null`, если он не задан.",
    )
    birthday: date | None = Field(
        default=None,
        description="Дата рождения или `null`, если ещё не указана.",
        examples=["1997-05-12"],
    )
    questionnaire: SelfQuestionnaire = Field(
        description="Анкета о себе: вкусы, характер, здоровье, ценности и быт.",
    )
    couple_questionnaire: CoupleMemberQuestionnaire = Field(
        default_factory=CoupleMemberQuestionnaire,
        description="Личные ответы на вопросы текущей пары. Без партнёра поля пустые.",
    )
    couple_questionnaire_version: str | None = Field(
        default=None,
        description="Версия состава пары для редактирования личных ответов. Без партнёра — null.",
        examples=[COUPLE_QUESTIONNAIRE_VERSION_EXAMPLE],
    )
    legacy_couple_questionnaire: CoupleMemberQuestionnaire = Field(
        description="Старые личные ответы без привязки к паре. Видны только владельцу профиля.",
        json_schema_extra={"readOnly": True},
    )
    created_at: datetime = Field(description="Момент регистрации.")


class UserShort(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": "e9d4fbcc-a250-4b76-a2fc-4dd5fd442fde",
                    "display_name": "Ann",
                    "avatar_url": None,
                }
            ]
        },
    )

    id: uuid.UUID = Field(description="Идентификатор пользователя.")
    display_name: str = Field(description="Отображаемое имя.")
    avatar_url: str | None = Field(
        default=None,
        description="Ссылка на аватар или `null`.",
    )


class UserUpdate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "dependentSchemas": {
                "couple_questionnaire": {
                    "required": ["couple_questionnaire_version"],
                    "properties": {"couple_questionnaire_version": {"type": "string"}},
                }
            },
            "examples": [
                {"display_name": "Ann Cooper", "birthday": "1997-05-12"},
                {
                    "questionnaire": {
                        "taste_and_preferences": {"favorite_food": "Паста"},
                    }
                },
                {
                    "couple_questionnaire_version": COUPLE_QUESTIONNAIRE_VERSION_EXAMPLE,
                    "couple_questionnaire": {
                        "meeting_and_history": {"first_impression": "Показался спокойным"},
                    }
                },
                {"avatar_url": None},
            ]
        }
    )

    display_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description=(
            "Новое имя. Поле обязательное по смыслу: `null` вернёт `422`, а отсутствие поля "
            "в теле оставит имя без изменений."
        ),
        examples=["Ann Cooper"],
    )
    avatar_url: str | None = Field(
        default=None,
        max_length=1024,
        description=(
            "Новая ссылка на аватар. Передайте `null`, чтобы очистить аватар. "
            "Если поля нет в теле, оно не изменится."
        ),
        examples=["https://cdn.example.com/avatars/ann.png"],
    )
    birthday: date | None = Field(
        default=None,
        description=(
            "Дата рождения. Передайте `null`, чтобы очистить. Если поля нет в теле, "
            "оно не изменится."
        ),
        examples=["1997-05-12"],
    )
    questionnaire: SelfQuestionnaire | None = Field(
        default=None,
        description=(
            "Анкета о себе. Меняются только переданные поля. Передайте `null`, чтобы "
            "очистить анкету целиком."
        ),
    )
    couple_questionnaire: CoupleMemberQuestionnaire | None = Field(
        default=None,
        description=(
            "Личные ответы на вопросы текущей пары. Доступны при двух участниках. "
            "Меняются только переданные поля. "
            "Передайте `null`, чтобы очистить их целиком."
        ),
    )
    couple_questionnaire_version: str | None = Field(
        default=None,
        pattern=r"^[a-f0-9]{64}$",
        description=(
            "Версия состава пары, полученная при открытии формы личных ответов. "
            "Обязательна вместе с `couple_questionnaire`."
        ),
        examples=[COUPLE_QUESTIONNAIRE_VERSION_EXAMPLE],
    )

    @model_validator(mode="after")
    def require_couple_questionnaire_version(self) -> "UserUpdate":
        if (
            "couple_questionnaire" in self.model_fields_set
            and self.couple_questionnaire_version is None
        ):
            raise ValueError("couple_questionnaire_version is required with couple_questionnaire")
        return self

    @model_validator(mode="after")
    def reject_null_display_name(self) -> "UserUpdate":
        if self.display_name is None and "display_name" in self.model_fields_set:
            raise ValueError("'display_name' cannot be null")
        return self
