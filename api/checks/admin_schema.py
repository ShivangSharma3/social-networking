"""Isolated PostgreSQL upgrade, bootstrap race and restricted-login verification."""

import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from .picture_e2e import sample, sessions, upload, worker
from .run import api, database, issuer

PREVIOUS = "fa677f386c95"


def command(env, module, *args, blocked=None):
    result = subprocess.run(
        [sys.executable, "-m", module, *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if blocked:
        assert result.returncode != 0 and blocked in result.stderr, result.stderr
    elif result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout


def rehearsal(url, login):
    env = dict(os.environ, DATABASE_URL=url)

    def migrate(*args, **kwargs):
        return command(env, "alembic", *args, **kwargs)

    migrate("upgrade", PREVIOUS)
    a, b, event = uuid4(), uuid4(), uuid4()
    with psycopg.connect(url.replace("+psycopg", ""), autocommit=True) as db:
        db.execute(
            "INSERT INTO accounts(id,subject,status) VALUES (%s,'bob','active'),(%s,'moderator','unknown')",
            (a, b),
        )
        db.execute("INSERT INTO admin_grants VALUES (%s),(%s)", (a, b))
        db.execute(
            "INSERT INTO admin_events(id,subject,event) VALUES (%s,'bob','allowed')",
            (event,),
        )
        migrate("upgrade", "head", blocked="Review unsupported account statuses")
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            PREVIOUS,
        )
        db.execute("UPDATE accounts SET status='active' WHERE id=%s", (b,))
        migrate("upgrade", "head")
        migrate("downgrade", PREVIOUS)
        migrate("upgrade", "head")
        migrate("check")
        assert db.execute("SELECT count(*) FROM account_roles").fetchone() == (0,)
        assert db.execute(
            "SELECT event,request_id FROM admin_events WHERE id=%s", (event,)
        ).fetchone() == ("allowed", None)
        print(
            "Upgrade refused unknown status. Populated round trip preserved grants and history."
        )

        def stage(ids):
            owner, moderator = ids
            return command(
                env,
                "app.role_cli",
                "--owner",
                str(owner),
                "--moderator",
                str(moderator),
                "--reason",
                "Test migration",
                "--apply",
            )

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(stage, [(a, b), (a, b)]))
        assert len([r for r in results if "Already staged" in r]) == 1
        assert db.execute("SELECT count(*) FROM admin_grants").fetchone() == (2,)
        assert db.execute(
            "SELECT count(*) FROM accounts WHERE access_version=2"
        ).fetchone() == (2,)
        assert db.execute(
            "SELECT count(*),count(distinct request_id) FROM admin_events WHERE action='role.grant'"
        ).fetchone() == (2, 1)
        migrate("downgrade", PREVIOUS, blocked="Preserve access decisions")
        args = [
            "--owner",
            str(a),
            "--moderator",
            str(b),
            "--reason",
            "Reviewed activation",
            "--apply",
            "--activate",
        ]
        db.execute("DELETE FROM admin_grants WHERE account_id=%s", (b,))
        command(env, "app.role_cli", *args, blocked="Review every existing grant")
        db.execute("INSERT INTO admin_grants VALUES (%s)", (b,))
        command(env, "app.role_cli", *args)
        command(env, "app.role_cli", *args, blocked="Bootstrap is closed")
        command(
            env,
            "app.operator_cli",
            "grant",
            "bob",
            blocked="Legacy grant changes are disabled",
        )
        migrate("downgrade", "ca15a004d067", blocked="Cannot return to legacy grants")
        try:
            db.execute("DELETE FROM admin_grants WHERE account_id=%s", (a,))
        except psycopg.errors.InsufficientPrivilege:
            pass
        else:
            raise AssertionError("Legacy grants were mutable")
        print("Concurrent first-owner requests staged once. Unsafe downgrade refused.")
    command(env, "app.runtime_privileges", login)
    runtime = make_url(url).set(username=login)
    with psycopg.connect(
        str(runtime.set(drivername="postgresql")), autocommit=True
    ) as db:
        for statement in (
            "SELECT * FROM admin_events",
            "DELETE FROM audit_history",
            "UPDATE audit_history SET action='changed'",
            "DELETE FROM admin_events",
            "TRUNCATE admin_events",
            "UPDATE admin_events SET event='changed'",
            "ALTER TABLE admin_events DISABLE TRIGGER USER",
            "SELECT * FROM admin_grants",
            "DELETE FROM admin_grants",
            "DELETE FROM account_roles",
            "UPDATE account_roles SET role='owner'",
            "INSERT INTO account_roles(account_id,role) SELECT id,'owner' FROM accounts",
            "UPDATE accounts SET status='active'",
            "UPDATE admin_policy_guard SET bootstrap_request_id=NULL",
        ):
            try:
                db.execute(statement)
            except psycopg.errors.InsufficientPrivilege:
                continue
            raise AssertionError(statement)
        for actor, target in [(b, a), (a, a)]:
            assert db.execute(
                "SELECT public.change_staff_role(%s,%s,2,'auditor',true,'Denied',%s)",
                (actor, target, uuid4()),
            ).fetchone() == (None,)
    with issuer() as (iss, key), tempfile.TemporaryDirectory() as tmp:
        origin = "http://localhost:3000"
        live = dict(
            env,
            DATABASE_URL=str(runtime),
            CLERK_ISSUER=iss,
            WEB_ORIGIN=origin,
            APP_ENV="test",
            ADMIN_ORIGIN=origin,
            CLERK_AUDIENCE="",
            PICTURE_STORAGE="local",
            PICTURE_ROOT=tmp,
        )
        tokens = sessions(iss, key, origin)
        member = {"Authorization": "Bearer " + tokens["alice"]}
        mod = {"Authorization": "Bearer " + tokens["moderator"]}
        with (
            api(live) as base,
            httpx.Client(base_url=base, trust_env=False, timeout=20) as client,
        ):
            uid = client.put("/v1/me", headers=member).raise_for_status().json()["id"]
            client.put("/v1/me", headers=mod).raise_for_status()
            client.post(
                "/v1/me/profile",
                headers=member,
                json={"username": "alice", "display_name": "Alice"},
            ).raise_for_status()
            upload(client, member, 1, sample(False)).raise_for_status()
            # Reuse the very same JWT before, during and after suspension.
            profile = "/v1/me/profile"
            baseline = client.get(profile, headers=member).raise_for_status().json()
            image = (
                client.get(profile + "/picture", headers=member)
                .raise_for_status()
                .content
            )
            target = f"/v1/admin/users/{uid}"
            commands = []
            for action, previous, current, version in [
                ("suspend", "active", "suspended", 1),
                ("restore", "suspended", "active", 2),
            ]:
                result = client.post(
                    target + "/" + action,
                    headers=mod,
                    json={"version": version, "reason": "Case 45"},
                ).raise_for_status()
                assert result.json() == {
                    "status": current,
                    "access_version": version + 1,
                }
                commands.append((result.headers["X-Request-ID"], previous, current))
                if action == "suspend":
                    assert client.put("/v1/me", headers=member).status_code == 403
                    assert client.get(profile, headers=member).status_code == 403
                    assert (
                        client.get(profile + "/picture", headers=member).status_code
                        == 403
                    )
            assert client.get(profile, headers=member).json() == baseline
            assert client.get(profile + "/picture", headers=member).content == image
            with psycopg.connect(url.replace("+psycopg", "")) as operator:
                for trace, previous, current in commands:
                    assert operator.execute(
                        "SELECT actor_account_id, target_id::text, previous_status, new_status FROM admin_events WHERE request_id=%s",
                        (trace,),
                    ).fetchall() == [(b, uid, previous, current)]
            print(
                "Same signed member token blocked, restored, and profile and picture preserved."
            )
            assert client.get("/v1/admin/me", headers=mod).json()["status"] == "active"
            client.get("/v1/admin/users", headers=mod).raise_for_status()
            removed = client.post(
                f"/v1/admin/users/{uid}/picture/removal",
                headers=mod,
                json={"version": 2, "reason": "Test 42"},
            ).raise_for_status()
            worker(live, "deleted")
            with psycopg.connect(url.replace("+psycopg", "")) as operator:
                assert operator.execute(
                    "SELECT actor_account_id, target_id::text, action, outcome FROM admin_events WHERE request_id=%s",
                    (removed.headers["X-Request-ID"],),
                ).fetchall() == [(b, uid, "picture.remove", "allowed")]
                owner = {"Authorization": "Bearer " + tokens["bob"]}
                assert client.get("/v1/admin/audit", headers=mod).status_code == 403
                listed = (
                    client.get(
                        "/v1/admin/audit",
                        params={"request_id": commands[0][0]},
                        headers=owner,
                    )
                    .raise_for_status()
                    .json()["items"]
                )
                assert len(listed) == 1 and "reason" not in listed[0]
                opened = client.get(
                    "/v1/admin/audit/" + listed[0]["id"], headers=owner
                ).raise_for_status()
                assert opened.json()["reason"] == "Case 45"
                assert operator.execute(
                    "SELECT read_event_id::text FROM admin_events WHERE request_id=%s",
                    (opened.headers["X-Request-ID"],),
                ).fetchall() == [(listed[0]["id"],)]
                print("Restricted history reads and event reference verified.")

                def role_change(token, target, version, role="owner", action="revoke"):
                    return client.post(
                        f"/v1/admin/users/{target}/roles/{action}",
                        headers=token,
                        json=dict(version=version, role=role, reason="Reviewed case"),
                    )

                role_change(owner, b, 2, "moderator").raise_for_status()
                assert operator.execute(
                    "SELECT count(*) FROM admin_grants WHERE account_id=%s", (b,)
                ).fetchone() == (1,)
            denied = client.get("/v1/admin/users", headers=mod)
            assert denied.status_code == 403
            with psycopg.connect(url.replace("+psycopg", "")) as operator:
                assert operator.execute(
                    "SELECT actor_account_id, action, outcome FROM admin_events WHERE request_id=%s",
                    (denied.headers["X-Request-ID"],),
                ).fetchall() == [(b, "directory.list", "denied")]
            assert (
                role_change(owner, b, 3, action="grant")
                .raise_for_status()
                .json()["access_version"]
                == 4
            )
            start = Barrier(2)

            def revoke(args):
                start.wait(timeout=5)
                return role_change(*args)

            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(revoke, [(owner, b, 4), (mod, a, 2)]))
            assert sorted(r.status_code for r in results) == [200, 403]
            with psycopg.connect(url.replace("+psycopg", "")) as operator:
                assert operator.execute(
                    "SELECT count(*) FROM accounts a JOIN account_roles r ON a.id=r.account_id WHERE a.status='active' AND r.role='owner'"
                ).fetchone() == (1,)
            for token, result in zip([owner, mod], results, strict=True):
                assert (
                    client.get("/v1/admin/users", headers=token).status_code
                    == result.status_code
                )
            print("Concurrent revocations left exactly one active Owner.")
        assert not list((Path(tmp) / "avatars").iterdir())
    migrate("downgrade", "b946de180af2", blocked="Preserve audit read references")
    print("Restricted login passed API, worker and denied privilege checks.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    login = "cp42_" + uuid4().hex
    with psycopg.connect(
        host=str(Path(os.environ["SOCK"]).resolve(strict=True)),
        port=5432,
        user="postgres",
        dbname="postgres",
        autocommit=True,
    ) as root:
        root.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(login)))
        try:
            with database() as url:
                rehearsal(url, login)
        finally:
            root.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(login)))
