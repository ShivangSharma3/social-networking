const assert = require("node:assert/strict");
const { createApi } = require(process.env.CLIENTS + "/profile/api.js");
const { read, AccessError } = require(process.env.CLIENTS + "/admin/client.js");
const signal = AbortSignal.timeout(15000);
const token = (who) => async () => process.env[who];
const [a, b] = ["A_TOKEN", "B_TOKEN"].map((who) =>
  createApi(token(who), signal),
);
const directory = (path = "", who = "A_TOKEN") =>
  read(token(who), path, signal);
async function check() {
  const phase = process.argv[2];
  if (phase === "create") {
    const first = await a.provision(),
      second = await b.provision();
    assert.notEqual(first.id, second.id);
    const old = await a.save(
      {
        username: "iris_test",
        display_name: "Iris",
        bio: "draft",
        date_of_birth: "1995-01-01",
      },
      null,
    );
    await b.save(
      { username: "jun_test", display_name: "Jun", bio: "private B" },
      null,
    );
    const saved = await a.save({ bio: "private A" }, old);
    const other = await b.read();
    await assert.rejects(a.save({ bio: "stale" }, old), { status: 409 });
    for (const key of ["account_id", "owner_id", "role"]) {
      await assert.rejects(
        a.save(
          { bio: "unexpected", [key]: key === "role" ? "admin" : second.id },
          saved,
        ),
        { status: 422 },
      );
    }
    assert.deepEqual(await a.read(), saved);
    assert.deepEqual(await b.read(), other);
    await assert.rejects(directory(), AccessError);
  } else if (phase === "restart") {
    assert.equal((await a.read()).bio, "private A");
    assert.equal((await b.read()).bio, "private B");
    const first = await directory("?limit=1");
    assert.ok(first.has_more && first.next_cursor);
    const next = await directory(
      "?limit=1&cursor=" + encodeURIComponent(first.next_cursor),
    );
    assert.equal(next.has_more, false);
    const rows = [...first.items, ...next.items];
    assert.deepEqual(rows.map((r) => r.username).sort(), [
      "iris_test",
      "jun_test",
    ]);
    const result = await directory("?q=JUN");
    assert.equal(result.items.length, 1);
    assert.equal(result.items[0].username, "jun_test");
    const detail = await directory("/" + result.items[0].id);
    assert.equal(detail.access_version, 1);
    assert.deepEqual(detail.roles, []);
    assert.deepEqual(detail.allowed_actions.sort(), [
      "pictures.remove",
      "pictures.status",
      "roles.grant",
      "users.suspend",
    ]);
    const { roles, access_version, allowed_actions, ...basic } = detail;
    for (const row of [...rows, basic, ...result.items]) {
      assert.deepEqual(Object.keys(row).sort(), [
        "created_at",
        "display_name",
        "id",
        "profile_completed",
        "status",
        "username",
      ]);
    }
    assert.deepEqual(await directory("/stats"), {
      total: 2,
      active: 2,
      completed: 2,
      pending: 0,
    });
    for (const who of ["B_TOKEN", "STALE_TOKEN"])
      await assert.rejects(directory("", who), AccessError);
    await assert.rejects(createApi(token("EXPIRED_TOKEN"), signal).read(), {
      status: 401,
    });
  } else {
    await assert.rejects(directory(), AccessError);
  }
  console.log("Passed", phase);
}
check().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
