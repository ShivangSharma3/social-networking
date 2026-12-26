// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { test, expect, vi, beforeEach, afterEach } from "vitest";
import Directory from "../app/admin/Directory";
vi.mock("@clerk/nextjs", () => ({ SignOutButton: () => "Sign out" }));
const row = {
  id: "id1",
  username: "alice",
  display_name: "Alice",
  profile_completed: true,
  status: "active",
  created_at: "2026-03-02T14:20:12Z",
};
const first = { items: [row], has_more: true, next_cursor: "abc=" };
const stats = { total: 2, active: 2, completed: 1, pending: 1 };
const reply = (data, status = 200) => ({
  ok: status === 200,
  status,
  json: async () => data,
});
let root, host, request;
const btn = (label) =>
  [...host.querySelectorAll("button")].find((b) =>
    b.textContent.includes(label),
  );
const click = async (label) => act(async () => btn(label).click());
const mount = async () =>
  act(async () => root.render(<Directory getToken={async () => "token"} />));
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.useFakeTimers();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  request = vi
    .fn()
    .mockResolvedValueOnce(reply(first))
    .mockResolvedValueOnce(reply(stats));
  vi.stubGlobal("fetch", request);
  HTMLDialogElement.prototype.showModal = vi.fn();
  HTMLDialogElement.prototype.close = vi.fn();
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
test("page history and debounced search reset", async () => {
  await mount();
  expect(btn("Previous").disabled).toBe(true);
  const second = {
    items: [
      {
        ...row,
        id: "id2",
        username: null,
        display_name: null,
        profile_completed: false,
      },
    ],
    next_cursor: null,
    has_more: false,
  };
  request.mockResolvedValueOnce(reply(second));
  await click("Next");
  expect(request.mock.calls.at(-1)[0]).toContain("cursor=abc%3D");
  expect(host.textContent).toContain("Unnamed member");
  expect(btn("Next").disabled).toBe(true);
  request.mockResolvedValueOnce(reply(first));
  await click("Previous");
  expect(request.mock.calls.at(-1)[0]).not.toContain("cursor=");
  request.mockResolvedValueOnce(reply(second));
  await click("Next");
  const input = host.querySelector("input");
  request.mockResolvedValueOnce(reply(first));
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    ).set.call(input, "alice");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => vi.advanceTimersByTimeAsync(350));
  const url = request.mock.calls.at(-1)[0];
  expect(url).toContain("q=alice");
  expect(url).not.toContain("cursor=");
  expect(host.textContent).toContain("Page 1");
});
test("details fetch fresh data and close", async () => {
  await mount();
  request.mockResolvedValueOnce(reply(row));
  await click("View");
  expect(request.mock.calls.at(-1)[0]).toMatch(/users\/id1$/);
  expect(host.querySelector("dialog").textContent).toContain("id1");
  await click("Close");
  expect(host.querySelector("dialog")).toBeNull();
});
test("denied detail removes the previous directory", async () => {
  await mount();
  request.mockResolvedValueOnce(reply({}, 403));
  await click("View");
  expect(host.textContent).toContain("Access unavailable");
  expect(host.textContent).not.toContain("Alice");
});
test("changing filters cancels old data and displays empty state", async () => {
  await mount();
  request.mockResolvedValueOnce(reply({ items: [], next_cursor: null }));
  const control = host.querySelector("select");
  await act(async () => {
    control.value = "suspended";
    control.dispatchEvent(new Event("change", { bubbles: true }));
  });
  expect(request.mock.calls.at(-1)[0]).toContain("status=suspended");
  expect(host.textContent).toContain("No matching accounts");
});
