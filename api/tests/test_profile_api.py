import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import sqlalchemy as sa

from app.db.database import Session
from app.dependencies import username_limit
from app.models import accounts, profiles
from tests.api_helpers import client, headers

PATH = "/v1/me/profile"


def signup():
    h = headers(uuid.uuid4().hex)
    response = client.put("/v1/me", headers=h)
    assert response.status_code == 200
    return h, uuid.UUID(response.json()["id"])


def payload(**changes):
    return {
        "username": "Test_" + uuid.uuid4().hex[:12],
        "display_name": "  Alice  ",
    } | changes


def check(h, name):
    return client.get(f"/v1/usernames/{name}/availability", headers=h)


def test_create_and_check():
    h, uid = signup()
    data = payload(
        date_of_birth="2000-02-29",
        website="https://example.com",
        location="Delhi",
        bio="Hello",
    )
    name = data["username"].lower()
    assert check(h, data["username"]).json() == {"username": name, "available": True}
    result = client.post(PATH, headers=h, json=data)
    assert result.status_code == 201 and "no-store" in result.headers["cache-control"]
    body = result.json()
    assert body["username"] == name and body["display_name"] == "Alice"
    assert body["date_of_birth"] == "2000-02-29" and body["version"] == 1
    assert body["website"] == "https://example.com/" and "account_id" not in body
    with Session.begin() as db:
        assert (
            db.scalar(
                sa.select(profiles.c.account_id).where(profiles.c.username == name)
            )
            == uid
        )
    other, _ = signup()
    assert check(other, name.upper()).json() == {"username": name, "available": False}
    assert check(other, "Admin").status_code == 422


@pytest.mark.parametrize(
    "changes",
    [
        {"account_id": str(uuid.uuid4())},
        {"role": "admin"},
        {"status": "active"},
        {"version": 7},
        {"username": "AdMin"},
        {"username": "ab"},
        {"username": "bad-name"},
        {"username": "x" * 31},
        {"display_name": "  "},
        {"bio": "x" * 501},
        {"location": "a\x00b"},
        {"date_of_birth": "2999-01-01"},
        {"date_of_birth": "2025-02-29"},
        {"date_of_birth": 0},
        {"website": "javascript:alert(1)"},
        {"website": "https://user:password@example.com"},
    ],
)
def test_reject_invalid(changes):
    h, _ = signup()
    assert client.post(PATH, headers=h, json=payload(**changes)).status_code == 422


def test_access():
    h = headers(uuid.uuid4().hex)
    signed, uid = signup()
    with Session.begin() as db:
        db.execute(
            accounts.update().where(accounts.c.id == uid).values(status="suspended")
        )
    for token, status in [({}, 401), (h, 404), (signed, 403)]:
        assert client.post(PATH, headers=token, json=payload()).status_code == status
        assert check(token, "sample").status_code == status


@pytest.mark.parametrize("same_account", [True, False])
def test_concurrent_claims(same_account):
    a, _ = signup()
    b = a if same_account else signup()[0]
    data = payload()
    second = payload() if same_account else payload(username=data["username"].lower())
    start = Barrier(2)

    def attempt(pair):
        start.wait(timeout=5)
        return client.post(PATH, headers=pair[0], json=pair[1])

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, [(a, data), (b, second)]))
    assert sorted(r.status_code for r in results) == [201, 409]
    loser = next(i for i, r in enumerate(results) if r.status_code == 409)
    assert results[loser].json()["error"]["code"] == (
        "PROFILE_EXISTS" if same_account else "USERNAME_TAKEN"
    )
    if not same_account:
        assert (
            client.post(PATH, headers=[a, b][loser], json=payload()).status_code == 201
        )


def test_limit_per_member(monkeypatch):
    a, _ = signup()
    b, _ = signup()
    monkeypatch.setattr(username_limit, "MAX_CHECKS", 1)
    assert check(a, "sample").status_code == 200
    limited = check(a, "sample")
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0
    assert check(b, "sample").status_code == 200


def test_cors():
    for origin, status in [
        ("http://localhost:3000", 200),
        ("https://unknown.invalid", 400),
    ]:
        res = client.options(
            PATH,
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization,Content-Type",
            },
        )
        assert res.status_code == status


def onboard(**changes):
    h, uid = signup()
    response = client.post(PATH, headers=h, json=payload(**changes))
    assert response.status_code == 201
    return h, uid, response.json()


def test_private_get_partial_patch_and_clear():
    h, _, original = onboard(bio="Before", location="Delhi", date_of_birth="2000-01-01")
    res = client.get(PATH, headers=h)
    assert res.json() == original and "no-store" in res.headers["cache-control"]
    saved = client.patch(
        PATH,
        headers=h,
        json={
            "version": 1,
            "display_name": "  Bob ",
            "website": "https://example.com",
            "location": None,
            "gender": "example",
            "date_of_birth": "1998-01-02",
        },
    )
    assert saved.status_code == 200 and "no-store" in saved.headers["cache-control"]
    body = saved.json()
    assert body == original | {
        "version": 2,
        "display_name": "Bob",
        "website": "https://example.com/",
        "location": None,
        "gender": "example",
        "date_of_birth": "1998-01-02",
        "updated_at": body["updated_at"],
    }
    assert body["updated_at"] != original["updated_at"]
    clear = dict.fromkeys(["bio", "date_of_birth", "gender", "location", "website"])
    result = client.patch(PATH, headers=h, json={"version": 2, **clear})
    assert result.status_code == 200
    assert all(result.json()[k] is None for k in clear)
    assert result.json()["version"] == 3
    assert client.get(PATH, headers=h).json() == result.json()


def test_profile_scope():
    a, _, original = onboard(bio="Alice")
    b, uid, other = onboard(bio="Bob")
    target = f"{PATH}?account_id={uid}"
    assert client.get(target, headers=a).json() == original
    saved = client.patch(target, headers=a, json={"version": 1, "bio": "Updated"})
    assert saved.status_code == 200 and saved.json()["username"] == original["username"]
    assert client.get(PATH, headers=b).json() == other


def test_missing_and_inactive():
    missing, _ = signup()
    disabled, uid, _ = onboard()
    with Session.begin() as db:
        db.execute(
            accounts.update().where(accounts.c.id == uid).values(status="suspended")
        )
    for h, status in [
        ({}, 401),
        (headers(uuid.uuid4().hex), 404),
        (missing, 404),
        (disabled, 403),
    ]:
        assert client.get(PATH, headers=h).status_code == status
        assert (
            client.patch(
                PATH, headers=h, json={"version": 1, "bio": "edit"}
            ).status_code
            == status
        )
    assert client.post(PATH, headers=missing, json=payload()).status_code == 201


@pytest.mark.parametrize(
    "data",
    [
        {"version": 1},
        {"bio": "no version"},
        {"version": 0, "bio": "invalid"},
        {"version": True, "bio": "bool"},
        {"version": "1", "bio": "text"},
        {"version": 1, "display_name": None},
        {"version": 1, "display_name": "  "},
        {"version": 1, "username": "rename"},
        {"version": 1, "account_id": str(uuid.uuid4())},
        {"version": 1, "role": "admin"},
        {"version": 1, "status": "active"},
        {"version": 1, "created_at": "2026-01-01"},
        {"version": 1, "updated_at": "2026-01-01"},
        {"version": 1, "bio": "a" * 501},
        {"version": 1, "date_of_birth": "2999-12-31"},
        {"version": 1, "website": "javascript:alert(1)"},
    ],
)
def test_bad_patch_never_writes(data):
    h, _, original = onboard()
    assert client.patch(PATH, headers=h, json=data).status_code == 422
    assert client.get(PATH, headers=h).json() == original


def test_same_version_race_and_reviewed_retry():
    h, _, original = onboard(bio="original")
    start = Barrier(2)

    def save(text):
        start.wait(timeout=5)
        return client.patch(
            PATH, headers=h, json={"version": original["version"], "bio": text}
        )

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, ["phone", "laptop"]))
    assert sorted(r.status_code for r in results) == [200, 409]
    winner = next(r.json() for r in results if r.status_code == 200)
    loser = next(r.json() for r in results if r.status_code == 409)
    assert loser["error"]["code"] == "PROFILE_VERSION_CONFLICT"
    current = client.get(PATH, headers=h).json()
    assert current == winner and current["version"] == 2
    assert current["bio"] in ("phone", "laptop")
    stale = client.patch(PATH, headers=h, json={"version": 1, "location": "Berlin"})
    assert stale.status_code == 409
    assert client.get(PATH, headers=h).json() == winner
    retry = client.patch(
        PATH, headers=h, json={"version": current["version"], "location": "Berlin"}
    )
    assert retry.json()["version"] == 3 and retry.json()["bio"] == winner["bio"]
    assert retry.json()["location"] == "Berlin"


def test_patch_preflight():
    response = client.options(
        PATH,
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert response.status_code == 200
    assert "PATCH" in response.headers["access-control-allow-methods"]


def test_picture_presence_is_owner_output_only():
    h, _, created = onboard()
    current = client.get(PATH, headers=h).json()
    edited = client.patch(PATH, headers=h, json={"version": 1, "bio": "Hi"}).json()
    for view in (created, current, edited):
        assert view["has_picture"] is False
        assert "avatar_key" not in view and "picture_url" not in view
    assert edited["version"] == 2


@pytest.mark.parametrize(
    "field,value", [("has_picture", True), ("avatar_key", "private/key")]
)
def test_reject_picture_fields_without_reflecting_or_writing_them(field, value):
    h, _ = signup()
    data = payload()
    invalid = client.post(PATH, headers=h, json={**data, field: value})
    assert client.get(PATH, headers=h).status_code == 404
    saved = client.post(PATH, headers=h, json=data).json()
    patch = client.patch(
        PATH, headers=h, json={"version": 1, "bio": "unexpected", field: value}
    )
    for res in (invalid, patch):
        assert res.status_code == 422
        assert "no-store" in res.headers["cache-control"]
        issue = res.json()["detail"][0]
        assert issue["loc"] == ["body", field]
        assert issue["type"] == "extra_forbidden"
        assert "input" not in issue
    assert client.get(PATH, headers=h).json() == saved
