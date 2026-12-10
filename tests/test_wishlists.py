import hashlib
import json

import pytest_asyncio
from sqlalchemy import func, select

from app.models.buildin import RequestReplay
from app.models.wishlist import (
    WishlistCard,
    WishlistComment,
    WishlistFolder,
    WishlistReaction,
)

API = "/api/v1/couple/wishlists"


async def join_couple(client, inviter, invitee):
    response = await client.post("/api/v1/invitations", headers=inviter)
    assert response.status_code == 201, response.text
    code = response.json()["code"]
    response = await client.post(f"/api/v1/invitations/{code}/accept", headers=invitee)
    assert response.status_code == 200, response.text


@pytest_asyncio.fixture
async def couple_headers(client, make_couple, register, auth_headers):
    _, owner, _ = await make_couple()
    partner = auth_headers(await register("partner@example.com", display_name="Лена"))
    await join_couple(client, owner, partner)
    return owner, partner


async def get_folders(client, headers):
    response = await client.get(f"{API}/folders", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def get_cards(client, headers, **params):
    response = await client.get(f"{API}/cards", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def create_card(client, headers, folder, **values):
    response = await client.post(
        f"{API}/cards",
        json={"folder_id": folder["id"], "title": "Настольная игра", **values},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_default_folders_and_private_access(client, couple_headers, make_couple):
    owner, partner = couple_headers
    owner_folders = await get_folders(client, owner)
    partner_folders = await get_folders(client, partner)
    assert {folder["preset"] for folder in owner_folders} == {
        "dates",
        "goals",
        "travel",
        "places",
        "movies",
        "games",
        "personal_wishlist",
        "partner_gifts",
    }
    wishlists = [folder for folder in owner_folders if folder["is_wishlist"]]
    assert len(wishlists) == 2
    assert {folder["title"] for folder in wishlists} == {
        "Вишлист Test User",
        "Вишлист Лена",
    }
    assert all(not folder["allows_activities"] for folder in wishlists)
    response = await client.patch(
        "/api/v1/users/me", json={"display_name": "Елена"}, headers=partner
    )
    assert response.status_code == 200
    assert "Вишлист Елена" in {
        folder["title"] for folder in await get_folders(client, owner)
    }

    private = next(
        folder for folder in owner_folders if folder["preset"] == "partner_gifts"
    )
    assert private["id"] not in {folder["id"] for folder in partner_folders}
    card = await create_card(client, owner, private)
    assert not card["is_activity"]
    _, outsider, _ = await make_couple("outsider@example.com")
    for viewer in (partner, outsider):
        folders = await client.get(f"{API}/folders/{private['id']}", headers=viewer)
        assert folders.status_code == 404
        assert await get_cards(client, viewer, q="Настольная") == []
        assert (
            await client.get(
                f"{API}/cards", params={"folder_id": private["id"]}, headers=viewer
            )
        ).status_code == 404
        for path in (f"/cards/{card['id']}", f"/cards/{card['id']}/comments"):
            assert (await client.get(f"{API}{path}", headers=viewer)).status_code == 404
        assert (
            await client.put(
                f"{API}/cards/{card['id']}/reaction",
                json={"reaction": "like"},
                headers=viewer,
            )
        ).status_code == 404
    assert (
        await client.get(f"{API}/folders/{wishlists[0]['id']}", headers=outsider)
    ).status_code == 404


async def test_planned_status_is_hidden_and_completed_cards_are_archived(
    client, couple_headers
):
    owner, partner = couple_headers
    folder = next(
        folder
        for folder in await get_folders(client, owner)
        if folder["title"] == "Вишлист Test User"
    )
    created = await create_card(
        client, owner, folder, price_min="1200", price_max="1500", priority="high"
    )
    url = f"{API}/cards/{created['id']}"
    assert (
        await client.patch(url, json={"status": "planned"}, headers=owner)
    ).status_code == 403
    response = await client.patch(url, json={"status": "planned"}, headers=partner)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "planned"
    assert (await client.get(url, headers=owner)).json() == created
    query = {"q": "Настольная", "folder_id": folder["id"], "priority": "high"}
    assert await get_cards(client, owner, status="planned", **query) == []
    assert await get_cards(client, owner, status="active", **query) == [created]
    assert (await get_cards(client, partner, status="planned", **query))[0][
        "id"
    ] == created["id"]

    response = await client.patch(
        url, json={"title": "Другая игра", "status": "active"}, headers=owner
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "active"
    assert (await client.get(url, headers=partner)).json()["status"] == "planned"
    response = await client.patch(url, json={"status": "completed"}, headers=owner)
    assert response.json()["status"] == "completed"
    assert await get_cards(client, partner, folder_id=folder["id"]) == []
    assert (await get_cards(client, partner, archived="true", q="Другая"))[0][
        "id"
    ] == created["id"]
    assert (await get_cards(client, owner, status="completed"))[0]["id"] == created[
        "id"
    ]


async def test_custom_folder_card_interactions_and_deletion(
    client, couple_headers, session_factory
):
    owner, partner = couple_headers
    response = await client.post(
        f"{API}/folders", json={"title": "Кино"}, headers=owner
    )
    assert response.status_code == 201, response.text
    folder = response.json()
    card = await create_card(client, owner, folder, price_min="500")
    assert card["is_activity"]
    folder_url = f"{API}/folders/{folder['id']}"
    card_url = f"{API}/cards/{card['id']}"
    response = await client.patch(folder_url, json={"is_wishlist": True}, headers=owner)
    assert response.status_code == 200, response.text
    assert not response.json()["allows_activities"]
    assert not (await client.get(card_url, headers=partner)).json()["is_activity"]
    assert (
        await client.patch(card_url, json={"is_activity": True}, headers=owner)
    ).status_code == 400
    assert (
        await client.patch(card_url, json={"price_max": "400"}, headers=owner)
    ).status_code == 400
    assert (
        await client.patch(card_url, json={"title": "   "}, headers=owner)
    ).status_code == 422

    response = await client.post(
        f"{card_url}/comments", json={"text": "Посмотрим?"}, headers=partner
    )
    assert response.status_code == 201, response.text
    comment = response.json()
    comment_url = f"{card_url}/comments/{comment['id']}"
    assert (await client.delete(comment_url, headers=owner)).status_code == 403
    response = await client.patch(
        comment_url, json={"text": "Посмотрим в пятницу?"}, headers=partner
    )
    assert response.status_code == 200
    assert (await client.get(f"{card_url}/comments", headers=owner)).json() == [
        response.json()
    ]

    assert (
        await client.put(
            f"{card_url}/reaction", json={"reaction": "like"}, headers=partner
        )
    ).status_code == 200
    response = await client.put(
        f"{card_url}/reaction", json={"reaction": "want"}, headers=partner
    )
    assert response.status_code == 200
    assert (await client.get(card_url, headers=owner)).json()["reactions"] == [
        response.json()
    ]
    assert (
        await client.delete(f"{card_url}/reaction", headers=partner)
    ).status_code == 204
    assert (await client.get(card_url, headers=owner)).json()["reactions"] == []
    assert (
        await client.put(
            f"{card_url}/reaction", json={"reaction": "maybe"}, headers=partner
        )
    ).status_code == 200

    assert (await client.delete(folder_url, headers=partner)).status_code == 403
    assert (await client.delete(folder_url, headers=owner)).status_code == 204
    assert (await client.get(card_url, headers=owner)).status_code == 404
    async with session_factory() as session:
        for model in (WishlistCard, WishlistComment, WishlistReaction):
            assert await session.scalar(select(func.count()).select_from(model)) == 0


async def test_leaving_removes_personal_folders_and_clears_plans(
    client,
    couple_headers,
    register,
    auth_headers,
    session_factory,
):
    owner, partner = couple_headers
    folders = await get_folders(client, owner)
    owner_folder = next(
        folder for folder in folders if folder["title"] == "Вишлист Test User"
    )
    partner_folder = next(
        folder for folder in folders if folder["title"] == "Вишлист Лена"
    )
    card = await create_card(client, owner, owner_folder)
    url = f"{API}/cards/{card['id']}"
    assert (
        await client.patch(url, json={"status": "planned"}, headers=partner)
    ).status_code == 200
    assert (
        await client.delete("/api/v1/couples/me", headers=partner)
    ).status_code == 204
    assert (
        await client.get(f"{API}/folders/{partner_folder['id']}", headers=owner)
    ).status_code == 404
    assert (await client.get(f"{API}/folders", headers=partner)).status_code == 404

    new_partner = auth_headers(
        await register("new@example.com", display_name="Новый партнёр")
    )
    await join_couple(client, owner, new_partner)
    assert (await client.get(url, headers=new_partner)).json()["status"] == "active"
    assert (
        await client.get(f"{API}/folders/{partner_folder['id']}", headers=new_partner)
    ).status_code == 404
    async with session_factory() as session:
        assert (
            await session.scalar(select(func.count()).select_from(WishlistFolder)) == 10
        )


async def test_remaining_partner_can_manage_shared_card_after_author_leaves(
    client, couple_headers
):
    owner, partner = couple_headers
    folder = next(
        folder
        for folder in await get_folders(client, owner)
        if folder["preset"] == "dates"
    )
    card = await create_card(client, partner, folder)
    url = f"{API}/cards/{card['id']}"
    assert (
        await client.patch(url, json={"title": "Свидание"}, headers=owner)
    ).status_code == 403
    assert (await client.delete(url, headers=owner)).status_code == 403
    assert (
        await client.delete("/api/v1/couples/me", headers=partner)
    ).status_code == 204

    response = await client.patch(url, json={"title": "Свидание"}, headers=owner)
    assert response.status_code == 200, response.text
    assert response.json()["title"] == "Свидание"
    assert response.json()["author"] == card["author"]
    assert (await client.delete(url, headers=owner)).status_code == 204
    assert (await client.get(url, headers=owner)).status_code == 404


async def test_moving_card_keeps_activity_when_destination_allows_it(
    client, make_couple
):
    _, headers, _ = await make_couple()
    folders = {
        folder["preset"]: folder for folder in await get_folders(client, headers)
    }
    card = await create_card(client, headers, folders["dates"], is_activity=False)
    url = f"{API}/cards/{card['id']}"

    response = await client.patch(
        url, json={"folder_id": folders["movies"]["id"]}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_activity"] is False
    response = await client.patch(
        url,
        json={"folder_id": folders["dates"]["id"], "is_activity": True},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_activity"] is True
    response = await client.patch(
        url, json={"folder_id": folders["goals"]["id"]}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_activity"] is False


async def test_card_currency_and_no_type_survive_updates_and_moves(client, make_couple):
    _, headers, _ = await make_couple()
    folders = {
        folder["preset"]: folder for folder in await get_folders(client, headers)
    }
    card = await create_card(client, headers, folders["dates"], is_activity=None)
    assert card["currency"] == "RUB"
    assert card["is_activity"] is None
    url = f"{API}/cards/{card['id']}"

    for currency in ("USD", "EUR", "KZT", "RUB"):
        response = await client.patch(url, json={"currency": currency}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["currency"] == currency
        assert response.json()["is_activity"] is None

    response = await client.patch(
        url, json={"folder_id": folders["goals"]["id"]}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert (await client.get(url, headers=headers)).json()["is_activity"] is None
    cards = await get_cards(client, headers, folder_id=folders["goals"]["id"])
    assert cards[0]["is_activity"] is None

    for activity in (False, None):
        response = await client.patch(url, json={"is_activity": activity}, headers=headers)
        assert response.status_code == 200, response.text
        assert (await client.get(url, headers=headers)).json()["is_activity"] is activity

    for currency in ("GBP", None):
        response = await client.post(
            f"{API}/cards",
            json={
                "folder_id": folders["dates"]["id"],
                "title": "Идея",
                "currency": currency,
            },
            headers=headers,
        )
        assert response.status_code == 422
        response = await client.patch(url, json={"currency": currency}, headers=headers)
        assert response.status_code == 422


async def test_card_creation_preserves_legacy_replay_keys(
    client, make_couple, session_factory
):
    _, headers, _ = await make_couple()
    folder = next(
        folder
        for folder in await get_folders(client, headers)
        if folder["preset"] == "dates"
    )
    headers = {**headers, "Idempotency-Key": "legacy-card"}
    url = f"{API}/cards"
    payload = {"folder_id": folder["id"], "title": "Идея"}
    response = await client.post(url, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["is_activity"] is True
    card_id = response.json()["id"]
    response = await client.post(url, json={**payload, "is_activity": None}, headers=headers)
    assert response.status_code == 409, response.text

    legacy_payload = {
        **payload,
        **dict.fromkeys(
            ("description", "photo_url", "link_url", "price_min", "price_max", "priority", "is_activity")
        ),
    }
    legacy_digest = hashlib.sha256(
        json.dumps(legacy_payload, sort_keys=True).encode()
    ).hexdigest()
    async with session_factory() as session:
        replay = await session.scalar(
            select(RequestReplay).where(RequestReplay.key == "legacy-card")
        )
        replay.digest = legacy_digest
        await session.commit()

    response = await client.post(url, json={**payload, "currency": "RUB"}, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["id"] == card_id
    response = await client.post(url, json={**payload, "is_activity": None}, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["id"] == card_id
    assert response.json()["is_activity"] is True
    response = await client.post(url, json={**payload, "currency": "USD"}, headers=headers)
    assert response.status_code == 409, response.text

    headers["Idempotency-Key"] = "card-without-type"
    payload.update(is_activity=None, currency="USD")
    response = await client.post(url, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    card = response.json()
    assert card["currency"] == "USD"
    assert card["is_activity"] is None
    response = await client.post(url, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    assert response.json()["id"] == card["id"]


async def test_patch_rejects_null_required_values_and_clears_optional_values(
    client, make_couple
):
    _, headers, _ = await make_couple()
    folder = next(
        folder
        for folder in await get_folders(client, headers)
        if folder["preset"] == "dates"
    )
    card = await create_card(client, headers, folder, description="Описание")
    cases = (
        (f"{API}/folders/{folder['id']}", {"is_private": None}, "photo_url"),
        (f"{API}/cards/{card['id']}", {"status": None}, "description"),
    )
    for url, invalid_payload, clear_field in cases:
        response = await client.patch(url, json=invalid_payload, headers=headers)
        assert response.status_code == 422
        response = await client.patch(url, json={clear_field: None}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()[clear_field] is None
