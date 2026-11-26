async def test_full_invitation_flow(client, make_couple, register, auth_headers):
    _, owner_headers, couple = await make_couple("owner@example.com")
    partner_tokens = await register("partner@example.com")
    partner_headers = auth_headers(partner_tokens)

    created = await client.post("/api/v1/invitations", headers=owner_headers)
    assert created.status_code == 201, created.text
    invitation = created.json()
    code = invitation["code"]
    assert invitation["status"] == "pending"

    active = await client.get("/api/v1/invitations/me", headers=owner_headers)
    assert active.status_code == 200
    assert active.json()["code"] == code

    preview = await client.get(f"/api/v1/invitations/{code}", headers=partner_headers)
    assert preview.status_code == 200
    assert preview.json()["inviter"]["display_name"] == "Test User"

    accepted = await client.post(f"/api/v1/invitations/{code}/accept", headers=partner_headers)
    assert accepted.status_code == 200, accepted.text
    accepted_couple = accepted.json()["couple"]
    members = accepted_couple["members"]
    assert len(members) == 2
    assert accepted_couple["my_role"] == "invitee"
    partner_id = next(
        member["id"] for member in members if member["id"] != couple["members"][0]["id"]
    )
    roles = {member["id"]: member["role"] for member in members}
    assert roles[couple["members"][0]["id"]] == "creator"
    assert roles[partner_id] == "invitee"

    owner_view = await client.get("/api/v1/couples/me", headers=owner_headers)
    assert len(owner_view.json()["members"]) == 2
    assert owner_view.json()["my_role"] == "creator"

    again = await client.post("/api/v1/invitations", headers=owner_headers)
    assert again.status_code == 409
    assert again.json()["code"] == "couple_is_full"


async def test_couple_read_returns_both_profiles_and_questionnaires(
    client, make_couple, register, auth_headers
):
    _, owner_headers, couple = await make_couple("owner@example.com")
    owner_id = couple["members"][0]["id"]

    await client.patch(
        "/api/v1/users/me",
        json={
            "birthday": "1997-05-12",
            "questionnaire": {
                "taste_and_preferences": {"favorite_food": "Паста"},
            },
        },
        headers=owner_headers,
    )
    await client.patch(
        "/api/v1/couples/me",
        json={"questionnaire": {"how_we_met": "Познакомились на выставке"}},
        headers=owner_headers,
    )

    partner_tokens = await register("partner@example.com", birthday="1995-08-03")
    partner_headers = auth_headers(partner_tokens)
    partner_me = await client.get("/api/v1/users/me", headers=partner_headers)
    partner_id = partner_me.json()["id"]
    await client.patch(
        "/api/v1/users/me",
        json={
            "couple_questionnaire": {
                "first_impression": "Показалась очень внимательной",
            }
        },
        headers=partner_headers,
    )

    created = await client.post("/api/v1/invitations", headers=owner_headers)
    code = created.json()["code"]
    accepted = await client.post(f"/api/v1/invitations/{code}/accept", headers=partner_headers)
    assert accepted.status_code == 200, accepted.text

    response = await client.get("/api/v1/couples/me", headers=owner_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["questionnaire"]["how_we_met"] == "Познакомились на выставке"

    members = {member["id"]: member for member in body["members"]}
    assert members[owner_id]["email"] == "owner@example.com"
    assert members[owner_id]["birthday"] == "1997-05-12"
    assert members[owner_id]["questionnaire"]["taste_and_preferences"]["favorite_food"] == "Паста"
    assert members[partner_id]["email"] == "partner@example.com"
    assert members[partner_id]["birthday"] == "1995-08-03"
    assert (
        members[partner_id]["couple_questionnaire"]["first_impression"]
        == "Показалась очень внимательной"
    )


async def test_invitation_requires_couple(client, register, auth_headers):
    tokens = await register("lonely@example.com")

    response = await client.post("/api/v1/invitations", headers=auth_headers(tokens))
    assert response.status_code == 409
    assert response.json()["code"] == "couple_required"


async def test_inviter_cannot_accept_own_invitation(client, make_couple, auth_headers):
    _, owner_headers, _ = await make_couple("owner@example.com")
    created = await client.post("/api/v1/invitations", headers=owner_headers)
    code = created.json()["code"]

    response = await client.post(f"/api/v1/invitations/{code}/accept", headers=owner_headers)
    assert response.status_code == 400
    assert response.json()["code"] == "cannot_accept_own_invitation"


async def test_user_in_couple_cannot_accept_another(client, make_couple, register, auth_headers):
    _, owner_headers, _ = await make_couple("owner@example.com")
    taken_tokens = await register("taken@example.com")
    taken_headers = auth_headers(taken_tokens)
    await client.post(
        "/api/v1/couples",
        json={"title": "Taken", "together_since": "2024-02-14"},
        headers=taken_headers,
    )

    created = await client.post("/api/v1/invitations", headers=owner_headers)
    code = created.json()["code"]

    response = await client.post(f"/api/v1/invitations/{code}/accept", headers=taken_headers)
    assert response.status_code == 409
    assert response.json()["code"] == "already_in_couple"


async def test_inviter_can_cancel_invitation(client, make_couple, auth_headers):
    _, owner_headers, _ = await make_couple("owner@example.com")
    created = await client.post("/api/v1/invitations", headers=owner_headers)
    code = created.json()["code"]

    response = await client.delete(f"/api/v1/invitations/{code}", headers=owner_headers)
    assert response.status_code == 204

    preview = await client.get(f"/api/v1/invitations/{code}", headers=owner_headers)
    assert preview.json()["status"] == "cancelled"

    active = await client.get("/api/v1/invitations/me", headers=owner_headers)
    assert active.json() is None


async def test_only_inviter_can_cancel(client, make_couple, register, auth_headers):
    _, owner_headers, _ = await make_couple("owner@example.com")
    other_tokens = await register("other@example.com")
    created = await client.post("/api/v1/invitations", headers=owner_headers)
    code = created.json()["code"]

    response = await client.delete(
        f"/api/v1/invitations/{code}",
        headers=auth_headers(other_tokens),
    )
    assert response.status_code == 403
    assert response.json()["code"] == "not_inviter"


async def test_unknown_invitation_code(client, register, auth_headers):
    tokens = await register("someone@example.com")

    response = await client.get(
        "/api/v1/invitations/DOESNOTEXIST",
        headers=auth_headers(tokens),
    )
    assert response.status_code == 404
    assert response.json()["code"] == "invitation_not_found"
