"""Exercise PostgreSQL constraints directly, independently of API validation."""

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.models import accounts, profiles


@pytest.fixture(scope="module")
def engine():
    test_engine = sa.create_engine(os.environ["TEST_DATABASE_URL"])
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def db(engine):
    with engine.connect() as connection:
        # Closing the uncommitted connection rolls back all fixture data.
        with connection.begin():
            yield connection
            connection.rollback()


def new_account(db):
    uid = uuid.uuid4()
    db.execute(accounts.insert().values(id=uid, subject=uid.hex))
    return uid


def make_profile(db, uid, **changes):
    values = {
        "account_id": uid,
        "username": uid.hex[:20],
        "display_name": "Test Member",
    }
    db.execute(profiles.insert().values(**(values | changes)))


def test_optional_profile_defaults_and_cascade(db):
    uid = new_account(db)
    query = sa.select(profiles).where(profiles.c.account_id == uid)
    assert db.execute(query).first() is None
    make_profile(db, uid)
    row = db.execute(query).one()
    assert row.version == 1 and row.date_of_birth is None
    assert row.created_at.tzinfo and row.updated_at == row.created_at
    db.execute(accounts.update().where(accounts.c.id == uid).values(status="suspended"))
    assert db.execute(query).one().account_id == uid
    db.execute(accounts.delete().where(accounts.c.id == uid))
    assert db.execute(query).first() is None


def test_shared_primary_key(db):
    uid = new_account(db)
    make_profile(db, uid)
    with pytest.raises(sa.exc.IntegrityError) as err:
        make_profile(db, uid, username=uuid.uuid4().hex[:20])
    assert err.value.orig.diag.constraint_name == "profiles_pkey"


def test_requires_existing_account(db):
    with pytest.raises(sa.exc.IntegrityError) as err:
        make_profile(db, uuid.uuid4())
    assert err.value.orig.diag.constraint_name == "fk_profiles_account"


def test_username_unique_across_accounts(db):
    uid = new_account(db)
    make_profile(db, uid)
    with pytest.raises(sa.exc.IntegrityError) as err:
        make_profile(db, new_account(db), username=uid.hex[:20])
    assert err.value.orig.diag.constraint_name == "uq_profiles_username"


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"username": "ab"}, "username_format"),
        ({"username": "Bad_Name"}, "username_format"),
        ({"username": "bad name"}, "username_format"),
        ({"username": "admin"}, "username_reserved"),
        ({"display_name": " \t\n"}, "display_name"),
        ({"date_of_birth": datetime.now(UTC).date() + timedelta(days=2)}, "birth_date"),
        ({"version": 0}, "version"),
    ],
)
def test_invalid_profile(db, changes, constraint):
    with pytest.raises(sa.exc.IntegrityError) as err:
        make_profile(db, new_account(db), **changes)
    assert err.value.orig.diag.constraint_name == "ck_profiles_" + constraint


def test_bio_limit(db):
    with pytest.raises(sa.exc.DataError) as err:
        make_profile(db, new_account(db), bio="x" * 501)
    assert err.value.orig.sqlstate == "22001"


def test_directory_index(db):
    indexes = sa.inspect(db).get_indexes("accounts")
    assert any(
        i["name"] == "ix_accounts_created_at_id"
        and i["column_names"] == ["created_at", "id"]
        for i in indexes
    )
