"""The expected decisions are deliberately independent of the implementation map."""

from dataclasses import replace
from itertools import combinations
from uuid import uuid4

import pytest

from app.core.exceptions import AccessDenied
from app.policies.admin import (
    AccessConflict,
    Account,
    Actor,
    Permission,
    Role,
    fresh_mfa,
    permissions,
    require,
    require_change,
)

NOW = 1700000000
MEMBER = Account(uuid4(), "active", frozenset())
STAFF = Account(uuid4(), "active", frozenset({Role.AUDITOR}))
ROLE_SETS = [frozenset(group) for n in range(4) for group in combinations(Role, n)]
EXPECTED = {
    "moderator": {
        "admin.read",
        "users.read",
        "users.suspend",
        "users.restore",
        "pictures.status",
        "pictures.remove",
    },
    "auditor": {"admin.read", "audit.read"},
    "owner": {
        "admin.read",
        "users.read",
        "users.suspend",
        "users.restore",
        "pictures.status",
        "pictures.remove",
        "roles.grant",
        "roles.revoke",
        "audit.read",
    },
}
GLOBAL = {"admin.read", "users.read", "audit.read"}


def actor(*roles):
    return Actor(Account(uuid4(), "active", frozenset(roles)), [1, 1], NOW)


@pytest.mark.parametrize("roles", ROLE_SETS)
def test_role_matrix_and_scope(roles):
    who = actor(*roles)
    expected = set().union(*(EXPECTED[r.value] for r in roles))
    assert {p.value for p in permissions(who, now=NOW)} == expected
    for p in Permission:
        for target in (
            None,
            MEMBER,
            STAFF,
            replace(STAFF, status="suspended"),
            who.account,
        ):
            if p.value in GLOBAL:
                permitted = target is None
            else:
                permitted = (
                    target is not None
                    and target.id != who.account.id
                    and (not target.roles or Role.OWNER in roles)
                )
            if permitted and p.value in expected:
                require(who, p, now=NOW, target=target)
            else:
                with pytest.raises(AccessDenied):
                    require(who, p, now=NOW, target=target)


@pytest.mark.parametrize(
    "factors,elapsed,ok",
    [
        ([1, 0], 0, True),
        ([1, 15], 59, True),
        ([1, 15], 60, False),
        ([1, 16], 0, False),
        ([0, -1], 0, False),
        ([1, True], 0, False),
        ([1, "0"], 0, False),
        ([None, 1], 0, False),
        ([1], 0, False),
        ([1, 2, 3], 0, False),
        (None, 0, False),
        ([0, 0], -1, False),
    ],
)
def test_mfa_age(factors, elapsed, ok):
    assert fresh_mfa(factors, NOW, NOW + elapsed) is ok
    who = replace(actor(Role.OWNER), factors=factors)
    assert bool(permissions(who, now=NOW + elapsed)) is ok


def test_fail_closed_on_unknown_data():
    owner = actor(Role.OWNER)
    for bad in (
        replace(owner.account, status="suspended"),
        replace(owner.account, status="unknown"),
        replace(owner.account, roles=frozenset({Role.OWNER, "unknown"})),
        replace(owner.account, roles=None),
    ):
        with pytest.raises(AccessDenied):
            require(replace(owner, account=bad), Permission.USERS_READ, now=NOW)
    for p in ("users.suspend", "future.admin", None):
        with pytest.raises(AccessDenied):
            require(owner, p, now=NOW, target=MEMBER)
    with pytest.raises(AccessDenied):
        require(owner, Permission.SUSPEND, now=NOW, target=replace(MEMBER, roles=None))


def test_status_and_role_transitions():
    moderator = actor(Role.MODERATOR)
    owner = actor(Role.OWNER)
    suspended = replace(MEMBER, status="suspended")
    kw = dict(now=NOW, active_owners=1)
    require_change(moderator, Permission.SUSPEND, MEMBER, **kw)
    require_change(moderator, Permission.RESTORE, suspended, **kw)
    require_change(owner, Permission.GRANT, MEMBER, role=Role.AUDITOR, **kw)
    require_change(
        owner,
        Permission.REVOKE,
        replace(STAFF, status="suspended"),
        role=Role.AUDITOR,
        **kw,
    )
    for action, target, role in (
        (Permission.SUSPEND, suspended, None),
        (Permission.RESTORE, MEMBER, None),
        (Permission.GRANT, suspended, Role.OWNER),
        (Permission.GRANT, STAFF, Role.AUDITOR),
        (Permission.REVOKE, MEMBER, Role.AUDITOR),
    ):
        with pytest.raises(AccessConflict):
            require_change(owner, action, target, role=role, **kw)
    for action, role in [
        (Permission.GRANT, "owner"),
        (Permission.REVOKE, None),
        (Permission.SUSPEND, Role.OWNER),
        (Permission.PICTURE_REMOVE, None),
    ]:
        with pytest.raises(AccessDenied):
            require_change(owner, action, MEMBER, role=role, **kw)


def test_last_owner_guard_requires_current_count():
    owner = actor(Role.OWNER)
    other = actor(Role.OWNER).account
    for action, role in [(Permission.SUSPEND, None), (Permission.REVOKE, Role.OWNER)]:
        for count in (None, True, 0, 1):
            with pytest.raises(AccessConflict):
                require_change(
                    owner, action, other, now=NOW, role=role, active_owners=count
                )
        require_change(owner, action, other, now=NOW, role=role, active_owners=2)
