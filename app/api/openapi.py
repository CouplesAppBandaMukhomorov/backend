from copy import deepcopy

from fastapi import FastAPI
from pydantic.json_schema import models_json_schema

from app.schemas.errors import ErrorResponse, ValidationErrorResponse

ERROR_CODES: dict[str, tuple[int, str]] = {
    "avatar_invalid": (400, "Нужен один статический JPEG, PNG или WebP до 16 мегапикселей."),
    "avatar_too_large": (413, "Файл аватара превышает 5 МиБ."),
    "avatar_not_found": (404, "Аватар отсутствует или недоступен."),
    "avatar_save_failed": (500, "Не удалось обновить аватар профиля."),
    "avatar_storage_error": (502, "Хранилище аватарок вернуло ошибку или недоступно."),
    "avatar_storage_unconfigured": (503, "Для аватарок нужен настроенный S3, а для загрузки также API_SERVER_URL."),
    "automatic_event_read_only": (403, "Важную дату изменяют в профиле участника или пары."),
    "card_not_schedulable": (400, "Карточка недоступна для планирования по статусу или признаку активности."),
    "date_forbidden": (403, "Действие доступно только автору свидания или его партнёру согласно роли."),
    "date_not_finished": (409, "Подтверждённое свидание ещё не закончилось либо не было подтверждено."),
    "date_not_found": (404, "Свидание отсутствует или недоступно участнику."),
    "date_transition_conflict": (409, "Переход из текущего состояния согласования недопустим."),
    "date_version_conflict": (409, "Загрузите событие заново и отправьте актуальную версию."),
    "google_instance_missing": (502, "Google не вернул вхождение серии с указанным исходным временем."),
    "idempotency_conflict": (409, "Повторный запрос использует прежний ключ с другим payload."),
    "invalid_cursor": (400, "Используйте next_cursor из предыдущей страницы."),
    "invalid_date_event": (400, "Свидание должно быть одиночным совместным событием."),
    "invalid_event_owner": (400, "Владельцем персонального события может быть участник пары."),
    "invalid_event_scope": (400, "Измените настройки повторения или принадлежности на уровне серии."),
    "invalid_photo_url": (400, "Превышена допустимая длина URL фотографии."),
    "invalid_recurrence": (400, "Дата окончания повторов предшествует первому событию."),
    "notification_not_found": (404, "Уведомление недоступно текущему участнику."),
    "email_delivery_unavailable": (500, "SMTP для подтверждения смены адреса не настроен."),
    "google_identity_mismatch": (403, "Google-токен выдан для другого аккаунта."),
    "invalid_email_confirmation": (400, "Токен смены email недействителен, использован или истёк."),
    "google_link_proof_required": (409, "Для первой привязки подтвердите вход паролем существующего аккаунта."),
    "invalid_push_endpoint": (400, "Адрес push-подписки не поддерживается или уже зарегистрирован."),
    "invalid_push_keys": (400, "Ключи подписки не соответствуют формату Web Push."),
    "push_subscription_not_found": (404, "Подписка недоступна текущему пользователю."),
    "empty_search_query": (400, "Введите непустую строку поиска."),
    "invalid_credentials": (401, "Неверный email или пароль либо у аккаунта нет пароля, потому что он создан через Google."),
    "missing_token": (401, "Заголовок `Authorization` не передан."),
    "invalid_token": (401, "Access-токен повреждён, истёк или передан не тот тип токена (например, refresh вместо access)."),
    "invalid_oauth_state": (401, "Подписанный `state` в Google OAuth недействителен или истёк. Нужно заново начать подключение через `GET /google/connect`."),
    "not_inviter": (403, "Отменить приглашение может только тот, кто его создал."),
    "google_access_denied": (403, "Google отказал в доступе: права отозваны пользователем или недостаточны для операции."),
    "invalid_google_token": (400, "Google `id_token` недействителен, истёк или выдан для другого приложения."),
    "invalid_current_password": (400, "Текущий пароль неверен или у аккаунта нет пароля."),
    "google_email_not_verified": (400, "Email в Google-аккаунте не подтверждён, вход отклонён."),
    "cannot_accept_own_invitation": (400, "Нельзя принять собственное приглашение."),
    "calendar_not_available": (400, "Календарь недоступен подключённому Google-аккаунту."),
    "calendar_not_writable": (400, "Календарь доступен только для чтения, привязать его нельзя."),
    "calendar_event_invalid": (400, "Сохранённое событие нужно исправить перед переносом. Его ID указан в `detail`."),
    "empty_update": (400, "В `PATCH` не передано ни одного поля для изменения."),
    "invalid_time_range": (400, "`time_max` не больше `time_min`."),
    "invalid_event_time": (400, "Время события задано неверно: проверьте формат начала и конца и их порядок."),
    "couple_not_found": (404, "Пользователь не состоит в паре, поэтому пара недоступна."),
    "not_in_couple": (404, "Попытка выйти из пары, но пользователь в ней не состоит."),
    "invitation_not_found": (404, "Приглашение с таким кодом не найдено."),
    "calendar_not_found": (404, "Календарь или событие не найдены либо недоступны."),
    "note_not_found": (404, "Заметка не найдена или принадлежит другой паре."),
    "wishlist_folder_not_found": (404, "Папка Копилки не найдена или недоступна участнику."),
    "wishlist_card_not_found": (404, "Карточка Копилки не найдена или недоступна участнику."),
    "wishlist_comment_not_found": (404, "Комментарий не найден в этой карточке."),
    "wishlist_photo_not_found": (404, "Фото Копилки не найдено или недоступно участнику."),
    "wishlist_photo_invalid": (400, "Нужен один статический JPEG, PNG или WebP до 16 мегапикселей."),
    "wishlist_photo_too_large": (413, "Файл фото превышает 5 МиБ."),
    "wishlist_photo_save_failed": (500, "Не удалось записать метаданные фото."),
    "wishlist_photo_storage_error": (502, "Хранилище фото вернуло ошибку или недоступно."),
    "wishlist_photo_storage_unconfigured": (503, "Для фото нужен настроенный S3, а для загрузки также API_SERVER_URL."),
    "wishlist_forbidden": (403, "Текущему участнику не разрешено это изменение в Копилке."),
    "wishlist_activity_disabled": (400, "В папке отключены активности."),
    "wishlist_invalid_price": (400, "Для диапазона цен нужна нижняя граница не выше верхней."),
    "personal_data_consent_required": (409, "Для нового аккаунта Google нужны согласие и версия документа."),
    "email_already_registered": (409, "Email уже зарегистрирован."),
    "already_in_couple": (409, "Пользователь уже состоит в паре: создание второй пары или принятие ещё одного приглашения невозможно."),
    "couple_required": (409, "Сначала нужно создать пару, чтобы приглашать партнёра."),
    "couple_partner_required": (409, "Личные ответы на анкету пары доступны для редактирования после вступления партнёра."),
    "couple_questionnaire_version_mismatch": (409, "Состав пары изменился с момента открытия анкеты."),
    "couple_is_full": (409, "В паре уже два участника."),
    "invitation_not_active": (409, "Приглашение уже принято, отменено или просрочено."),
    "invitation_expired": (409, "Срок действия приглашения истёк."),
    "google_not_connected": (409, "Google-аккаунт не подключён, сначала нужно пройти `GET /google/connect`."),
    "google_reconnect_required": (409, "Google-аккаунт нужно подключить заново: refresh-токен отсутствует либо отозван."),
    "calendar_export_changed": (409, "Другой запрос изменил перенос. Повторите привязку."),
    "calendar_export_cleanup_failed": (409, "Не удалось очистить копии незавершённого переноса в прежнем Google-календаре."),
    "account_save_failed": (500, "Не удалось сохранить аккаунт или согласие. Повторите попытку позже."),
    "google_login_not_configured": (500, "На бэкенде не задан `GOOGLE_CLIENT_ID`, вход через Google недоступен."),
    "token_decryption_failed": (500, "Сохранённый Google-токен не удалось расшифровать: сменился `FERNET_KEY` или `JWT_SECRET`. Нужно подключить Google заново."),
    "google_api_error": (502, "Google Calendar API вернул ошибку. Текст ошибки Google приходит в поле `detail`."),
    "validation_error": (422, "Запрос не прошёл валидацию: подробности в массиве `errors`."),
}


def _error_table() -> str:
    rows = ["| HTTP | `code` | Когда приходит |", "| --- | --- | --- |"]
    for code, (status, description) in sorted(ERROR_CODES.items(), key=lambda item: (item[1][0], item[0])):
        rows.append(f"| {status} | `{code}` | {description} |")
    return "\n".join(rows)


API_DESCRIPTION = (
    "Бэкенд приложения для пар: регистрация, пары один-к-одному, приглашения и общий календарь, "
    "с возможностью подключения Google Calendar.\n"
    "\nСвидания и обычные события различаются полем `kind`. Для планирования из Копилки передайте `card_id`. "
    "Переходы согласования защищены `version`, повторы создания и отправки ответа — заголовком `Idempotency-Key`.\n"
    "Локальные напоминания, Web Push и подтверждение email обрабатывает `python -m app.worker`. "
    "Для Web Push задайте `WEB_PUSH_VAPID_PRIVATE_KEY` и `WEB_PUSH_VAPID_SUBJECT`. "
    "Для отправки письма задайте `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM` и `SMTP_SECURITY`.\n"
    "\n"
    "## Что нужно знать перед началом\n"
    "\n"
    "- **База URL.** Все эндпоинты живут под `/api/v1`. Пути ниже указаны относительно корня, "
    "итоговый адрес — `<хост>/api/v1/...`.\n"
    "- **Формат.** Тело запроса отправляйте как JSON. Для загрузки фото используйте "
    "`multipart/form-data`, для получения фото API возвращает `image/webp`.\n"
    "- **Даты и время.** ISO 8601: даты как `YYYY-MM-DD`, моменты времени — с таймзоной "
    "(`2026-10-14T19:00:00+03:00`) или с `Z`.\n"
    "- **Пустые ответы.** Эндпоинты с кодом `204` тела не возвращают вообще, не пытайтесь его распарсить.\n"
    "- **Идентификаторы.** Обычно UUID. Идентификаторы событий передавайте в API как строки.\n"
    "\n"
    "## Авторизация\n"
    "\n"
    "Все эндпоинты, кроме `/auth/*` и `/health`, требуют заголовок:\n"
    "\n"
    "```\n"
    "Authorization: Bearer <access_token>\n"
    "```\n"
    "\n"
    "Токены выдаются парой: `access_token` и `refresh_token`. Access-токен живёт 30 минут, "
    "refresh-токен — 30 дней. Точный срок access-токена возвращается в поле `expires_in` "
    "(в секундах) вместе с парой токенов.\n"
    "\n"
    "Когда access-токен истёк, сервер отвечает `401` с кодом `invalid_token`. Фронт должен вызвать "
    "`POST /auth/refresh` с `refresh_token`, получить новую пару и повторить исходный запрос. "
    "Если истёк и refresh-токен, сервер тоже вернёт `401` с кодом `invalid_token` — отправляйте "
    "пользователя на экран входа.\n"
    "\n"
    "Выхода из системы на бэкенде нет: logout — это удаление токенов на клиенте. Отозвать уже "
    "выданный токен нельзя, он действует до истечения срока.\n"
    "\n"
    "## Формат ошибок\n"
    "\n"
    "Любая ошибка возвращается в едином виде:\n"
    "\n"
    "```json\n"
    '{"detail": "Invalid or expired token", "code": "invalid_token"}\n'
    "```\n"
    "\n"
    "- `code` — то, на что нужно ветвить логику на фронте.\n"
    "- `detail` — техническое пояснение на английском для отладки. Показывать пользователю не нужно, "
    "лучше показывать свой текст по `code`.\n"
    "\n"
    "Ошибки валидации выглядят иначе: помимо `detail` и `code` там есть массив `errors` с путём до "
    "проблемного поля.\n"
    "\n"
    "```json\n"
    '{"detail": "Validation error", "code": "validation_error", '
    '"errors": [{"loc": ["body", "email"], "msg": "value is not a valid email address", "type": "value_error"}]}\n'
    "```\n"
    "\n"
    "### Полный список кодов ошибок\n"
    "\n"
    + _error_table()
    + "\n"
    "\n"
    "## Сценарий: регистрация и создание пары\n"
    "\n"
    "1. `POST /auth/register` (или `POST /auth/google`) — получить пару токенов. При "
    "регистрации по email можно сразу передать дату рождения, а заполнить её позже — через "
    "`PATCH /users/me`.\n"
    "2. `POST /couples` — создать пару. `title` и `together_since` обязательны, `wedding_date` "
    "опционален. Создатель сразу становится её участником с ролью `creator`, поэтому человек "
    "может быть только в одной паре.\n"
    "3. `PATCH /couples/me` — изменить название, дату начала отношений, дату свадьбы или "
    "таймзону. Из `together_since` бэкенд считает `days_together`.\n"
    "4. `GET /couples/me` — текущее состояние пары: участники и их роли, `my_role`, "
    "`days_together`, дата свадьбы и привязанный календарь.\n"
    "\n"
    "## Сценарий: приглашение партнёра\n"
    "\n"
    "1. Один партнёр создаёт пару (`POST /couples`), если она ещё не создана.\n"
    "2. `POST /invitations` — получить код вида `K9HAUV74` и срок жизни. Код действует 7 дней. "
    "Активное приглашение в паре всегда одно: создание нового отменяет предыдущее.\n"
    "3. Второй партнёр регистрируется и смотрит, кто приглашает и в какую пару: `GET /invitations/{code}`.\n"
    "4. `POST /invitations/{code}/accept` — вступить в пару. В ответ приходит пара с двумя участниками.\n"
    "5. Если передумал, создатель приглашения может отменить его: `DELETE /invitations/{code}`.\n"
    "\n"
    "`GET /invitations/me` возвращает активное приглашение текущей пары или `null`, если его нет, — "
    "удобно для экрана «ждём партнёра».\n"
    "\n"
    "## Сценарий: подключение Google Calendar\n"
    "\n"
    "Календарь пары сразу доступен обоим партнёрам. Если пара выбирает Google Calendar, "
    "достаточно подключить аккаунт одного партнёра. Бэкенд использует его токен для общих событий.\n"
    "\n"
    "1. `GET /google/connect` — бэкенд вернёт `authorization_url`, подписанный под конкретного пользователя.\n"
    "2. Фронт открывает этот URL, и пользователь даёт согласие в Google.\n"
    "3. Google редиректит на бэкенд, бэкенд обменивает код на токены и **редиректит пользователя на "
    "`FRONTEND_REDIRECT_URL`** с параметром `google=connected` или `google=error`.\n"
    "4. Поймав этот возврат, фронт проверяет состояние: `GET /google/connection` -> `{\"connected\": true}`.\n"
    "5. `GET /google/calendars` — список календарей аккаунта, доступных на запись. Показать выбор.\n"
    "6. `PUT /couple/calendar` с выбранным `calendar_id` — перенести локальные события и привязать "
    "календарь к паре. При ошибке переноса локальные события сохраняются, запрос можно повторить.\n"
    "\n"
    "Важные детали:\n"
    "\n"
    "- Ссылку из `/google/connect` нужно открывать в **системном браузере**. Google запрещает "
    "проводить согласие внутри iframe и такие запросы отклоняет.\n"
    "- Эндпоинт `/google/callback` в этой документации не показан: его вызывает только Google, "
    "фронт его не использует.\n"
    "- Заранее подобранный календарь можно не держать в состоянии: `GET /couples/me` возвращает "
    "поле `calendar`, а `GET /couple/calendar` — привязку напрямую. Значение `null` означает, "
    "что пара использует локальный календарь.\n"
    "- Календарь с правами только на чтение отклонится с кодом `calendar_not_writable`.\n"
    "- События читаются и пишутся в момент запроса, фоновой синхронизации нет. Если партнёр "
    "что-то поменял прямо в Google Calendar, это будет видно при следующем `GET /couple/calendar/events`.\n"
    "\n"
    "## События календаря\n"
    "\n"
    "- События хранятся в базе приложения до привязки Google-календаря. После привязки "
    "события хранятся в выбранном Google-календаре. Передавайте `event_id` из ответа как есть "
    "в `GET`/`PATCH`/`DELETE`. При переносе события сохраняют свои идентификаторы.\n"
    "- В `start` и `end` нужно передать ровно одно из двух: `date` (целый день) или `date_time` "
    "(конкретное время). Если передать оба или ни одного — `422`.\n"
    "- **Событие на весь день.** `end` в Google исключающий: чтобы сделать событие на один день, "
    "передайте `start.date = \"2026-06-01\"`, `end.date = \"2026-06-02\"`.\n"
    "- **Таймзона.** Если `date_time` без смещения, время трактуется в таймзоне из `time_zone`, "
    "а если её нет — в таймзоне пары. Неизвестная таймзона приводит к фолбэку на UTC.\n"
    "- **Окно выборки.** `GET /couple/calendar/events` без параметров вернёт события от текущего "
    "момента до +30 дней. В `time_min` и `time_max` передавайте ISO 8601 со смещением через `Z` "
    "либо кодируйте `+` как `%2B` — в query-строке сырой `+00:00` превратится в пробел и запрос упадёт с `422`.\n"
    "- **Серии событий.** Повторяющиеся события возвращаются развёрнутыми (`singleEvents`), то есть "
    "по объекту на каждое вхождение, отсортированными по началу. У вхождения свой `id` и поле "
    "`recurring_event_id` со ссылкой на базовое событие. Правки из приложения применяются только к "
    "этому вхождению, редактировать всю серию целиком нельзя.\n"
    "- **Лимит выдачи.** За один запрос возвращается максимум 5000 событий, пагинации нет — сужайте окно.\n"
    "\n"
    "## Заметки\n"
    "\n"
    "Заметки — собственные данные сервиса, а не Google: они лежат в нашей базе, доступны обоим "
    "партнёрам и не зависят от подключённого Google-аккаунта.\n"
    "\n"
    "- Заметка принадлежит паре, поэтому оба партнёра видят и меняют одни и те же заметки, "
    "права полностью равные.\n"
    "- Заголовок необязателен, текст обязателен. Заголовок обрезается по краям и из одних пробелов "
    "становится пустым, а текст из одних пробелов отклоняется с `422` — заметок-пустышек не будет. "
    "Внутренние переносы и отступы в тексте сохраняются как есть.\n"
    "- Удаление безвозвратное, корзины и восстановления нет.\n"
    "- В списке закреплённые идут первыми, дальше по времени последнего изменения. Постранично "
    "через `limit` и `offset`; признак последней страницы — вернулось меньше заметок, чем `limit`. "
    "Точного общего количества заметок в ответе нет.\n"
    "- `created_by` и `updated_by` показывают автора создания и последней правки: фронт может "
    "подписать «изменено Бобом».\n"
    "- Когда пара распускается (последний участник нажимает выход), заметки удаляются вместе с ней.\n"
    "\n"
    "## Ограничения\n"
    "\n"
    "- Пара строго один-к-одному: человек состоит максимум в одной паре.\n"
    "- У обоих партнёров полные равные права. `role` / `my_role` (`creator` или `invitee`) "
    "описывают только то, кто создал пару, и нужны для отображения, а не для ограничения доступа.\n"
    "- `PATCH` не умеет очищать необязательные поля события: `description` и `location` можно "
    "только заменить.\n"
    "- При привязанном Google-календаре `GET /couple/calendar/events` обращается к Google API.\n"
    "- Rate-limit на бэкенде не настроен.\n"
)

TAGS_METADATA = [
    {"name": "notifications", "description": "Уведомления и управление Web Push."},
    {"name": "activity", "description": "Лента доступных действий в пространстве пары."},
    {"name": "search", "description": "Поиск по карточкам, календарю и заметкам пары."},
    {
        "name": "auth",
        "description": (
            "Регистрация, вход по email и через Google, обновление токенов. "
            "Здесь же выдаётся пара `access_token` + `refresh_token`, которая нужна всем "
            "остальным эндпоинтам."
        ),
    },
    {
        "name": "users",
        "description": (
            "Профиль текущего пользователя: имя, аватар, дата рождения и анкеты. "
            "Анкета о себе и личные ответы на вопросы анкеты пары хранятся в профиле."
        ),
    },
    {
        "name": "couples",
        "description": (
            "Пара один-к-одному: создание, состояние, настройки и выход. "
            "Из `GET /couples/me` фронт берёт участников, их роли, даты рождения, анкеты, "
            "`my_role`, `together_since`, `wedding_date`, `days_together` и привязанный "
            "календарь."
        ),
    },
    {
        "name": "invitations",
        "description": (
            "Приглашение партнёра по коду. Код действует 7 дней, активное приглашение в паре "
            "всегда одно."
        ),
    },
    {
        "name": "google",
        "description": (
            "Подключение Google-аккаунта и выбор календаря. Полный пошаговый сценарий описан "
            "в разделе «Сценарий: подключение Google Calendar» в общем описании API."
        ),
    },
    {
        "name": "calendar",
        "description": (
            "Общий календарь пары, работа с локальными событиями и перенос в Google Calendar."
        ),
    },
    {
        "name": "notes",
        "description": (
            "Общие заметки пары: список, создание, чтение, изменение и удаление. "
            "Заметки принадлежат паре, а не отдельному человеку, поэтому оба партнёра видят "
            "и меняют одни и те же заметки с одинаковыми правами. Заметки хранятся в базе приложения."
        ),
    },
    {
        "name": "wishlists",
        "description": "Папки и карточки Копилки, вишлисты со скрытыми статусами, комментарии и реакции.",
    },
    {
        "name": "service",
        "description": "Служебные эндпоинты для мониторинга.",
    },
]

UNAUTHORIZED_DESCRIPTION = (
    "Нужен действующий access-токен в заголовке `Authorization: Bearer <access_token>`. "
    "Коды: `missing_token`, `invalid_token`."
)

VALIDATION_DESCRIPTION = (
    "Запрос не прошёл валидацию: неверный тип, отсутствующее обязательное поле, "
    "нарушены ограничения полей."
)

ERROR_REF = "#/components/schemas/ErrorResponse"
VALIDATION_REF = "#/components/schemas/ValidationErrorResponse"

UNAUTHORIZED_RESPONSE = {
    "description": UNAUTHORIZED_DESCRIPTION,
    "content": {"application/json": {"schema": {"$ref": ERROR_REF}}},
}

VALIDATION_RESPONSE = {
    "description": VALIDATION_DESCRIPTION,
    "content": {"application/json": {"schema": {"$ref": VALIDATION_REF}}},
}


def error_response(description: str) -> dict:
    return {
        "description": description,
        "content": {"application/json": {"schema": {"$ref": ERROR_REF}}},
    }


AVATAR_STORAGE_ERRORS = {
    502: error_response("Ошибка запроса к хранилищу. Код `avatar_storage_error`."),
    503: error_response("Хранилище аватарок не настроено. Код `avatar_storage_unconfigured`."),
}
AVATAR_READ_RESPONSES = {
    200: {
        "description": "Содержимое аватарки в формате WebP.",
        "content": {"image/webp": {"schema": {"type": "string", "format": "binary"}}},
    },
    404: error_response("Аватар отсутствует или недоступен. Код `avatar_not_found`."),
    **AVATAR_STORAGE_ERRORS,
}


def _collect_refs(node: object) -> set[str]:
    refs: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                refs.add(value)
            else:
                refs.update(_collect_refs(value))
    elif isinstance(node, list):
        for item in node:
            refs.update(_collect_refs(item))
    return refs


def _inject_shared_responses(schema: dict) -> None:
    for path_item in schema.get("paths", {}).values():
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            responses = operation.setdefault("responses", {})
            if operation.get("security") and "401" not in responses:
                responses["401"] = deepcopy(UNAUTHORIZED_RESPONSE)
            if "422" in responses:
                responses["422"] = deepcopy(VALIDATION_RESPONSE)


def _register_error_schemas(schema: dict) -> None:
    _, definitions = models_json_schema(
        [(ErrorResponse, "validation"), (ValidationErrorResponse, "validation")],
        ref_template="#/components/schemas/{model}",
    )
    schema["components"].setdefault("schemas", {}).update(definitions["$defs"])


def _tidy_components(schema: dict) -> None:
    components = schema.get("components", {})
    schemas = components.get("schemas", {})
    used_refs = _collect_refs(schema.get("paths", {}))
    for name in ("HTTPValidationError", "ValidationError"):
        if name in schemas and f"#/components/schemas/{name}" not in used_refs:
            del schemas[name]
    if "ErrorResponse" in schemas:
        schemas["ErrorResponse"]["x-error-codes"] = sorted(ERROR_CODES)


def install_openapi(app: FastAPI) -> None:
    original_openapi = app.openapi

    def custom_openapi() -> dict:
        if app.openapi_schema:
            return app.openapi_schema
        schema = original_openapi()
        _register_error_schemas(schema)
        _inject_shared_responses(schema)
        _tidy_components(schema)
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi
