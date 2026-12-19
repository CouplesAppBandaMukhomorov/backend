from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, StrictBool, field_validator

ConsentVersion = Literal["1.0"]


class RegisterRequest(BaseModel):
    personal_data_consent: StrictBool = Field(
        description="Явное согласие на обработку персональных данных.", json_schema_extra={"const": True},
    )
    document_version: ConsentVersion = Field(description="Версия показанного пользователю текста согласия.")

    email: EmailStr = Field(
        description="Email нового аккаунта. Он же логин, поэтому должен быть уникальным.",
        examples=["ann@example.com"],
    )
    password: str = Field(
        min_length=8,
        max_length=128,
        description="Пароль от 8 до 128 символов.",
        examples=["supersecret"],
    )
    display_name: str = Field(
        min_length=1,
        max_length=120,
        description="Отображаемое имя, его увидят партнёр и другие пользователи в паре.",
        examples=["Ann"],
    )
    birthday: date | None = Field(
        default=None,
        description=(
            "Дата рождения. Необязательна при регистрации: аккаунты через Google и старые "
            "пользователи могут заполнить её позже через `PATCH /users/me`."
        ),
        examples=["1997-05-12"],
    )

    @field_validator("personal_data_consent")
    @classmethod
    def require_consent(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Personal data consent is required")
        return value


class LoginRequest(BaseModel):
    email: EmailStr = Field(description="Email аккаунта.", examples=["ann@example.com"])
    password: str = Field(
        min_length=1,
        max_length=128,
        description="Пароль. Для аккаунта, созданного через Google, пароля нет.",
        examples=["supersecret"],
    )


class GoogleLoginRequest(BaseModel):
    personal_data_consent: StrictBool | None = Field(default=None, description="Обязательно для нового аккаунта.")
    document_version: ConsentVersion | None = Field(default=None, description="Версия показанного текста согласия.")
    current_password: SecretStr | None = Field(
        default=None, description="Пароль существующего аккаунта при первой привязке Google.",
    )
    id_token: str = Field(
        min_length=1,
        description="`id_token` из Google Sign-In. Календарные права здесь не нужны.",
        examples=["eyJhbGciOiJSUzI1NiIsImtpZCI6...<id_token>"],
    )


class RefreshRequest(BaseModel):
    refresh_token: str = Field(
        min_length=1,
        description="`refresh_token` из предыдущего ответа `TokenPair`.",
        examples=["eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...<refresh_token>"],
    )


class TokenPair(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...<access_token>",
                    "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...<refresh_token>",
                    "token_type": "bearer",
                    "expires_in": 1800,
                }
            ]
        }
    )

    access_token: str = Field(
        description="JWT для заголовка `Authorization: Bearer <access_token>`. Живёт 30 минут.",
    )
    refresh_token: str = Field(
        description="JWT для `POST /auth/refresh`. Живёт 30 дней.",
    )
    token_type: str = Field(
        default="bearer",
        description="Всегда `bearer`.",
        examples=["bearer"],
    )
    expires_in: int = Field(
        description="Срок жизни `access_token` в секундах. При значениях по умолчанию — 1800.",
        examples=[1800],
    )
