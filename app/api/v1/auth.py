from typing import Annotated

from fastapi import APIRouter, Body, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.openapi import error_response
from app.db.session import get_db
from app.schemas.auth import (
    GoogleLoginRequest,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPair,
)
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=TokenPair,
    status_code=status.HTTP_201_CREATED,
    summary="Зарегистрироваться по email",
    description=(
        "Создаёт аккаунт и сразу возвращает пару токенов, отдельный вызов входа не нужен. "
        "Пароль — от 8 до 128 символов.\n\n"
        "Передайте значение галочки `personal_data_consent` и версию показанного текста `document_version`. "
        "Сервер принимает только `true` и строку `1.0`. Иначе вернёт `422 validation_error`.\n\n"
        "Создание аккаунта не создаёт пару: чтобы стать участником, нужно вызвать `POST /couples` "
        "или принять приглашение."
    ),
    responses={
        409: error_response("Email уже зарегистрирован. Код: `email_already_registered`."),
        500: error_response("Не удалось сохранить аккаунт или согласие. Код: `account_save_failed`."),
    },
)
async def register(
    payload: Annotated[
        RegisterRequest,
        Body(
            openapi_examples={
                "basic": {
                    "summary": "Обычная регистрация",
                    "value": {
                        "email": "ann@example.com",
                        "password": "supersecret",
                        "display_name": "Ann",
                        "personal_data_consent": True,
                        "document_version": "1.0",
                        "birthday": "1997-05-12",
                    },
                }
            }
        ),
    ],
    db: AsyncSession = Depends(get_db),
) -> TokenPair:
    return await auth_service.register(db, payload)


@router.post(
    "/login",
    response_model=TokenPair,
    summary="Войти по email и паролю",
    description=(
        "Возвращает новую пару токенов.\n\n"
        "Если аккаунт создан через Google, пароля у него нет: такой вход вернёт `401` "
        "с кодом `invalid_credentials`. Для таких аккаунтов используйте `POST /auth/google`."
    ),
    responses={401: error_response("Неверный email или пароль. Код: `invalid_credentials`.")},
)
async def login(
    payload: Annotated[
        LoginRequest,
        Body(
            openapi_examples={
                "basic": {
                    "summary": "Обычный вход",
                    "value": {"email": "ann@example.com", "password": "supersecret"},
                }
            }
        ),
    ],
    db: AsyncSession = Depends(get_db),
) -> TokenPair:
    return await auth_service.login(db, payload)


@router.post(
    "/google",
    response_model=TokenPair,
    summary="Войти через Google",
    description=(
        "Принимает `id_token`, который фронт получает из Google Sign-In.\n\n"
        "Сначала отправьте только `id_token`. При `409 personal_data_consent_required` покажите текст согласия "
        "и галочку. После подтверждения повторите запрос с `id_token`, `personal_data_consent: true` "
        "и `document_version` (строка `1.0`). Неверная версия даст `422 validation_error`.\n\n"
        "При `409 google_link_proof_required` аккаунт уже существует, "
        "для привязки укажите `current_password`. Пароль продолжит работать.\n\n"
        "Скоупы календаря здесь **не запрашиваются**: это только вход. Доступ к календарю "
        "подключается отдельно через `GET /google/connect`."
    ),
    responses={
        400: error_response(
            "`id_token` недействителен, истёк, выдан другому приложению или email не подтверждён. "
            "Коды: `invalid_google_token`, `google_email_not_verified`."
        ),
        409: error_response(
            "Для регистрации нужно согласие (`personal_data_consent_required`), "
            "для привязки нужен пароль (`google_link_proof_required`)."
        ),
        500: error_response(
            "Не удалось сохранить аккаунт или согласие (`account_save_failed`) "
            "или не задан `GOOGLE_CLIENT_ID` (`google_login_not_configured`)."
        ),
    },
)
async def login_with_google(
    payload: Annotated[
        GoogleLoginRequest,
        Body(
            openapi_examples={
                "basic": {
                    "summary": "Вход по id_token от Google Sign-In",
                    "value": {"id_token": "eyJhbGciOiJSUzI1NiIsImtpZCI6...<id_token>"},
                },
                "registration": {
                    "summary": "Создание аккаунта после подтверждения согласия",
                    "value": {"id_token": "<id_token>", "personal_data_consent": True, "document_version": "1.0"},
                }
            }
        ),
    ],
    db: AsyncSession = Depends(get_db),
) -> TokenPair:
    return await auth_service.login_with_google(db, payload)


@router.post(
    "/refresh",
    response_model=TokenPair,
    summary="Обновить пару токенов",
    description=(
        "Принимает `refresh_token` и выдаёт новую пару.\n\n"
        "Вызывайте этот эндпоинт, когда любой другой запрос вернул `401` с кодом `invalid_token`, "
        "затем повторите исходный запрос с новым access-токеном.\n\n"
        "Отзыва токенов нет, поэтому старый refresh-токен остаётся валидным до истечения срока."
    ),
    responses={
        401: error_response(
            "Передан не refresh-токен либо он истёк и подпись не сходится. Код: `invalid_token`."
        )
    },
)
async def refresh(
    payload: Annotated[
        RefreshRequest,
        Body(
            openapi_examples={
                "basic": {
                    "summary": "Обновление по refresh-токену",
                    "value": {"refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...<refresh_token>"},
                }
            }
        ),
    ],
    db: AsyncSession = Depends(get_db),
) -> TokenPair:
    return await auth_service.refresh(db, payload.refresh_token)
