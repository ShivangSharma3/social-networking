"""Checkpoint 4.9. Exercise both origins, restricted writes and isolated recovery."""

import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import httpx
import jwt
import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from .admin_schema import command
from .picture_e2e import sample, upload, worker
from .run import api, database, fixture_owner, issuer

WEB = "http://localhost:3000"
STAFF = "http://localhost:3001"
USERS = "/v1/admin/users/"
ME = "/v1/admin/me"
AUDIT = "/v1/admin/audit"
NAMES = ("first", "second", "mod", "reviewer", "member")


def session(iss, key, subject, origin=STAFF, age=1):
    now = int(time.time())
    data = dict(
        iss=iss,
        iat=now,
        nbf=now,
        exp=now + 300,
        azp=origin,
        sub=subject,
        sid="fixture-" + subject,
    )
    if age is not None:
        data["fva"] = [1, age]
    token = jwt.encode(data, key, algorithm="RS256", headers={"kid": "local"})
    return {"Authorization": "Bearer " + token, "Origin": origin}


def business(db):
    return tuple(
        db.execute("SELECT * FROM " + table + " ORDER BY " + order).fetchall()
        for table, order in [
            ("accounts", "id"),
            ("account_roles", "account_id,role"),
            ("profiles", "account_id"),
            ("media_jobs", "object_key"),
            ("admin_policy_guard", "id"),
        ]
    )


def snapshot(db):
    return business(db), db.execute("SELECT * FROM admin_events ORDER BY id").fetchall()


@contextmanager
def server(url, env, login):
    runtime = str(make_url(url).set(username=login))
    with (
        api(dict(env, DATABASE_URL=runtime)) as base,
        httpx.Client(base_url=base, timeout=15, trust_env=False) as client,
    ):
        yield client


def verify_routes(client, db, ids, web, staff):
    """Run the full live admin inventory with no session, wrong origin and no role."""
    assert client.get("/readyz").raise_for_status().json()["ready"]
    paths = client.get("/openapi.json").raise_for_status().json()["paths"]
    event = db.execute("SELECT id FROM admin_events LIMIT 1").fetchone()[0]
    checked = 0
    for template, operations in paths.items():
        if not template.startswith("/v1/admin/"):
            continue
        path = template.format(account_id=ids["mod"], event_id=event)
        for method in operations:
            assert method in ("get", "post")
            body = None
            if method == "post":
                body = {"version": 2, "reason": "Route check"}
                if "/roles/" in path:
                    body["role"] = "moderator"
            for headers, expected in [
                ({}, 401),
                (web["first"], 401),
                (staff["member"], 403),
            ]:
                before = business(db)
                response = client.request(method, path, headers=headers, json=body)
                assert response.status_code == expected, (
                    template,
                    method,
                    response.status_code,
                )
                assert "no-store" in response.headers["Cache-Control"]
                assert before == business(db)
                if expected == 403:
                    assert db.execute(
                        "SELECT actor_account_id::text,outcome FROM admin_events WHERE request_id=%s",
                        (response.headers["X-Request-ID"],),
                    ).fetchall() == [(ids["member"], "denied")]
            checked += 1
    assert checked == 12
    print(
        "All 12 staff operations rejected anonymous, member-origin Owner and staff-origin member calls."
    )


def exercise(url, env, login, iss, key):
    command(env, "alembic", "upgrade", "head")
    command(env, "alembic", "check")
    command(env, "app.runtime_privileges", login)
    staff = {n: session(iss, key, n) for n in NAMES}
    web = {n: session(iss, key, n, WEB) for n in NAMES}
    with (
        server(url, env, login) as client,
        psycopg.connect(url.replace("+psycopg", ""), autocommit=True) as db,
    ):
        ids = {
            n: client.put("/v1/me", headers=web[n]).raise_for_status().json()["id"]
            for n in NAMES
        }
        fixture_owner(env, "first")
        member = web["member"]
        client.post(
            "/v1/me/profile",
            headers=member,
            json=dict(username="member49", display_name="Test member"),
        ).raise_for_status()
        upload(client, member, 1, sample(False)).raise_for_status()
        image = "/v1/me/profile/picture"
        original = client.get(image, headers=member).raise_for_status().content
        counts = {
            "allowed": 0,
            "denied": 0,
            "conflict": 0,
            "unauthenticated": 0,
            "rollback": 0,
        }
        actions = {
            "roles/grant": "role.grant",
            "roles/revoke": "role.revoke",
            "suspend": "account.suspend",
            "restore": "account.restore",
            "picture/removal": "picture.remove",
        }

        def mutate(actor, target, op, version, role=None, status=200, headers=None):
            before = business(db)
            body = dict(version=version, reason="Reviewed test case")
            if role:
                body["role"] = role
            r = client.post(
                USERS + ids[target] + "/" + op,
                headers=staff[actor] if headers is None else headers,
                json=body,
            )
            if r.status_code == 429:
                # Only a confirmed pre-handler refusal is safe to repeat in this fixture.
                assert (
                    business(db) == before
                    and r.json()["error"]["code"] == "RATE_LIMITED"
                )
                delay = int(r.headers["retry-after"])
                assert 1 <= delay <= 6
                time.sleep(delay + 0.1)
                r = client.post(
                    USERS + ids[target] + "/" + op,
                    headers=staff[actor] if headers is None else headers,
                    json=body,
                )
            assert r.status_code == status, (op, r.status_code, status)
            trace = r.headers["X-Request-ID"]
            events = db.execute(
                """SELECT actor_account_id::text,target_id::text,action,outcome,reason,affected_role
                   FROM admin_events WHERE request_id=%s""",
                (trace,),
            ).fetchall()
            outcome = {
                200: "allowed",
                401: "unauthenticated",
                403: "denied",
                409: "conflict",
                503: "rollback",
            }[status]
            counts[outcome] += 1
            if status != 200:
                assert before == business(db)
            if status in (401, 503):
                assert not events
            else:
                assert events == [
                    (
                        ids[actor],
                        ids[target],
                        actions[op],
                        outcome,
                        body["reason"] if status == 200 else None,
                        role,
                    )
                ]
            if status == 200:
                assert before != business(db)
                assert (
                    r.json().get(
                        "version" if op == "picture/removal" else "access_version"
                    )
                    == version + 1
                )
            return trace

        for target, role in [
            ("second", "owner"),
            ("mod", "moderator"),
            ("reviewer", "auditor"),
        ]:
            mutate("first", target, "roles/grant", 1, role)
        verify_routes(client, db, ids, web, staff)
        for name in NAMES:
            assert client.get(ME, headers=staff[name]).status_code == (
                403 if name == "member" else 200
            )
            assert client.get(USERS[:-1], headers=staff[name]).status_code == (
                200 if name in ("first", "second", "mod") else 403
            )
            assert client.get(AUDIT, headers=staff[name]).status_code == (
                200 if name in ("first", "second", "reviewer") else 403
            )
            assert client.get("/v1/me", headers=staff[name]).status_code == 401
            assert client.get(ME, headers=web[name]).status_code == 401
        assert client.get("/v1/me/profile", headers=web["first"]).status_code == 404
        assert client.get(image, headers=web["second"]).status_code == 404
        for headers in [
            {},
            web["first"],
            session(iss, key, "first", "http://localhost:3002"),
        ]:
            mutate("first", "member", "suspend", 1, status=401, headers=headers)
        for age in [None, -1, 16]:
            mutate(
                "first",
                "member",
                "suspend",
                1,
                status=403,
                headers=session(iss, key, "first", age=age),
            )
        for actor in ("member", "reviewer"):
            mutate(actor, "member", "suspend", 1, status=403)
        mutate("mod", "member", "roles/grant", 1, "owner", 403)
        mutate("mod", "reviewer", "suspend", 2, status=403)
        mutate("first", "first", "roles/revoke", 2, "owner", 403)
        mutate("first", "second", "roles/revoke", 1, "owner", 409)
        # Inject a database audit failure only in the synthetic database.
        db.execute(
            "ALTER TABLE admin_events ADD CONSTRAINT test_audit_failure CHECK(action <> 'account.suspend' OR outcome <> 'allowed') NOT VALID"
        )
        mutate("mod", "member", "suspend", 1, status=503)
        db.execute("ALTER TABLE admin_events DROP CONSTRAINT test_audit_failure")
        trace = mutate("mod", "member", "suspend", 1)
        assert client.put("/v1/me", headers=member).status_code == 403
        assert client.get(image, headers=member).status_code == 403
        mutate("first", "member", "roles/grant", 2, "auditor", 409)
        mutate("mod", "member", "restore", 1, status=409)
        mutate("second", "member", "restore", 2)
        assert client.get(image, headers=member).content == original
        mutate("mod", "member", "picture/removal", 1, status=409)
        mutate("mod", "member", "picture/removal", 2)
        assert client.get(image, headers=member).status_code == 404
        worker(
            dict(env, DATABASE_URL=str(make_url(url).set(username=login))), "deleted"
        )
        assert not list((Path(env["PICTURE_ROOT"]) / "avatars").iterdir())
        summary = (
            client.get(AUDIT, headers=staff["reviewer"], params=dict(request_id=trace))
            .raise_for_status()
            .json()["items"]
        )
        assert (
            len(summary) == 1
            and "subject" not in summary[0]
            and "reason" not in summary[0]
        )
        event_id = summary[0]["id"]
        detail = client.get(
            AUDIT + "/" + event_id, headers=staff["reviewer"]
        ).raise_for_status()
        assert detail.json()["reason"] == "Reviewed test case"
        assert db.execute(
            "SELECT read_event_id::text FROM admin_events WHERE request_id=%s AND action='audit.detail'",
            (detail.headers["X-Request-ID"],),
        ).fetchall() == [(event_id,)]
        mutate("second", "mod", "roles/revoke", 2, "moderator")
        mutate("mod", "member", "suspend", 3, status=403)
        mutate("first", "mod", "roles/grant", 3, "moderator")
        mutate("first", "reviewer", "roles/revoke", 2, "auditor")
        assert client.get(AUDIT, headers=staff["reviewer"]).status_code == 403
        mutate("second", "reviewer", "roles/grant", 3, "auditor")
        print("Five identities, separate signed origins, direct admin commands", counts)
        return snapshot(db), staff, member


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    login = "cp49_" + uuid4().hex
    copy = "cp49_restore_" + uuid4().hex
    with psycopg.connect(
        host=str(Path(os.environ["SOCK"]).resolve(strict=True)),
        port=5432,
        user="postgres",
        dbname="postgres",
        autocommit=True,
    ) as root:
        root.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(login)))
        try:
            with (
                database() as url,
                issuer() as (iss, key),
                tempfile.TemporaryDirectory() as tmp,
            ):
                source = make_url(url)
                assert source.database.startswith("cp27_")
                env = dict(
                    os.environ,
                    DATABASE_URL=url,
                    APP_ENV="test",
                    CLERK_ISSUER=iss,
                    CLERK_AUDIENCE="",
                    WEB_ORIGIN=WEB,
                    ADMIN_ORIGIN=STAFF,
                    PICTURE_STORAGE="local",
                    PICTURE_ROOT=tmp,
                )
                expected, staff, member = exercise(url, env, login, iss, key)
                # Clone only the stopped disposable database. Rehearse reopening with a cleaned permission set.
                root.execute(
                    sql.SQL(
                        "CREATE DATABASE {} OWNER network_local TEMPLATE {}"
                    ).format(sql.Identifier(copy), sql.Identifier(source.database))
                )
                try:
                    restored = str(source.set(database=copy))
                    operator = dict(env, DATABASE_URL=restored)
                    command(operator, "alembic", "check")
                    with psycopg.connect(
                        restored.replace("+psycopg", ""), autocommit=True
                    ) as db:
                        assert snapshot(db) == expected
                        db.execute(
                            sql.SQL("REVOKE SELECT ON audit_history FROM {}").format(
                                sql.Identifier(login)
                            )
                        )
                    with server(restored, operator, login) as client:
                        assert (
                            client.get(AUDIT, headers=staff["reviewer"]).status_code
                            == 503
                        )
                    command(operator, "app.runtime_privileges", login)
                    with server(restored, operator, login) as client:
                        assert (
                            client.get(AUDIT, headers=staff["reviewer"]).status_code
                            == 200
                        )
                        assert (
                            client.get(AUDIT, headers=staff["mod"]).status_code == 403
                        )
                        assert (
                            client.get(ME, headers=staff["second"]).status_code == 200
                        )
                        assert (
                            client.get("/v1/me/profile", headers=member).json()[
                                "username"
                            ]
                            == "member49"
                        )
                    print(
                        "Stopped database clone matched all business and audit rows. Denied view failed closed. Operator repaired permissions and restricted API recovered."
                    )
                finally:
                    root.execute(
                        sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                            sql.Identifier(copy)
                        )
                    )
        finally:
            root.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(login)))


if __name__ == "__main__":
    main()
