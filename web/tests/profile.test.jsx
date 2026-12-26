// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, afterEach, expect, test, vi } from "vitest";
import Member from "../app/profile/Member";
vi.mock("@clerk/nextjs", () => ({
  useClerk: () => ({}),
  SignOutButton: () => "Sign out",
}));
const profile = {
  display_name: "Alice",
  username: "alice",
  bio: "First",
  version: 1,
  has_picture: false,
  location: "Delhi",
};
let host, root, request;
const reply = (body, status = 200) => ({
  status,
  ok: status < 400,
  json: async () => body,
});
const getToken = async () => "test";
const mount = async (response = reply(profile)) => {
  request
    .mockResolvedValueOnce(reply({ id: "id1" }))
    .mockResolvedValueOnce(response);
  await act(async () => root.render(<Member getToken={getToken} />));
};
const q = (selector) => host.querySelector(selector);
const click = async (el) => act(async () => el.click());
const type = async (id, value) =>
  act(async () => {
    const el = q("#" + id);
    Object.getOwnPropertyDescriptor(
      Object.getPrototypeOf(el),
      "value",
    ).set.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
const lastBody = () => JSON.parse(request.mock.calls.at(-1)[1].body);
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  request = vi.fn();
  vi.stubGlobal("fetch", request);
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
test("onboarding debounces checks, blocks taken names and saves a private draft", async () => {
  vi.useFakeTimers();
  await mount(reply({}, 404));
  await type("display_name", "Alice");
  await type("username", "alex");
  await type("username", "ALICE");
  expect(q("article").textContent).toContain("@alice");
  request.mockResolvedValueOnce(reply({ available: false }));
  await act(async () => vi.advanceTimersByTimeAsync(400));
  expect(request).toHaveBeenCalledTimes(3);
  expect(q("[type=submit]").disabled).toBe(true);
  await type("username", "alice2");
  request.mockResolvedValueOnce(reply({ available: true }));
  await act(async () => vi.advanceTimersByTimeAsync(400));
  request.mockResolvedValueOnce(reply({ ...profile, username: "alice2" }, 201));
  await click(q("[type=submit]"));
  expect(request.mock.calls.at(-1)[1].method).toBe("POST");
  expect(lastBody()).toEqual({ display_name: "Alice", username: "alice2" });
  expect(host.textContent).toContain("Profile created");
});
test("cancel discards edits and clearing a field sends only null plus version", async () => {
  await mount();
  await click(q(".profile-grid button"));
  await type("bio", "draft");
  await click(q(".actions .plain"));
  expect(host.textContent).not.toContain("draft");
  await click(q(".profile-grid button"));
  expect(q("#bio").value).toBe("First");
  await type("bio", "");
  request.mockResolvedValueOnce(reply({ ...profile, bio: null, version: 2 }));
  await click(q("[type=submit]"));
  expect(lastBody()).toEqual({ version: 1, bio: null });
  expect(request.mock.calls.at(-1)[1].method).toBe("PATCH");
  expect(host.textContent).toContain("Changes saved");
});
test("conflict keeps draft, incorporates unedited fields and waits for explicit retry", async () => {
  await mount();
  await click(q(".profile-grid button"));
  await type("bio", "draft");
  const newer = { ...profile, version: 2, bio: "Remote", location: "Paris" };
  request
    .mockResolvedValueOnce(
      reply({ error: { code: "PROFILE_VERSION_CONFLICT" } }, 409),
    )
    .mockResolvedValueOnce(reply(newer));
  await click(q("[type=submit]"));
  expect(q(".review").textContent).toContain("Remote");
  expect(q(".review button").disabled).toBe(true);
  await click(qAllRadios()[1]);
  await click(q(".review button"));
  expect(q("#bio").value).toBe("draft");
  expect(q("#location").value).toBe("Paris");
  expect(request).toHaveBeenCalledTimes(4);
  request.mockResolvedValueOnce(reply({ ...newer, bio: "draft", version: 3 }));
  await click(q("[type=submit]"));
  expect(lastBody()).toEqual({ version: 2, bio: "draft" });
});
function qAllRadios() {
  return host.querySelectorAll("input[type=radio]");
}
test("failed load offers retry instead of opening onboarding", async () => {
  await mount(reply({}, 503));
  expect(q("form")).toBeNull();
  request
    .mockResolvedValueOnce(reply({ id: "id1" }))
    .mockResolvedValueOnce(reply(profile));
  await click(q(".load button"));
  expect(q("h1").textContent).toBe("Alice");
});
test("failure to save preserves the draft", async () => {
  await mount();
  await click(q(".profile-grid button"));
  await type("bio", "unsaved");
  request.mockResolvedValueOnce(reply({}, 503));
  await click(q("[type=submit]"));
  expect(q("#bio").value).toBe("unsaved");
  expect(q("[role=alert]")).toBeTruthy();
});
test("retry a failed availability check without retyping", async () => {
  vi.useFakeTimers();
  await mount(reply({}, 404));
  await type("display_name", "Alice");
  await type("username", "alex");
  request.mockResolvedValueOnce(reply({}, 503));
  await act(async () => vi.advanceTimersByTimeAsync(400));
  expect(q("[type=submit]").disabled).toBe(true);
  request.mockResolvedValueOnce(reply({ available: true }));
  await click(q("#availability button"));
  await act(async () => vi.advanceTimersByTimeAsync(400));
  expect(q("[type=submit]").disabled).toBe(false);
});

test("onboarding uses a local silhouette, then reacts to the name without fetching an image", async () => {
  await mount(reply({}, 404));
  const picture = () => q('article [role="img"]');
  expect(picture().getAttribute("aria-label")).toBe(
    "Profile picture placeholder",
  );
  expect(picture().querySelector("svg")).toBeTruthy();
  await type("display_name", "   ada    lovelace   byron ");
  expect(picture().textContent).toBe("AL");
  expect(picture().getAttribute("aria-label")).toContain("AL");
  await type("display_name", "e\u0301mile 👩🏽‍💻");
  expect(picture().textContent).toBe("É👩🏽‍💻");
  await type("display_name", "  ");
  expect(picture().querySelector("svg")).toBeTruthy();
  expect(request).toHaveBeenCalledTimes(2);
});

test("the saved card and the editor share the placeholder and cancel restores it", async () => {
  await mount();
  const text = () => q('article [role="img"]').textContent;
  expect(text()).toBe("A");
  expect(q('article img, input[type="file"]')).toBeNull();
  await click(q(".profile-grid button"));
  await type("display_name", "Kim Lee");
  expect(text()).toBe("KL");
  await click(q(".actions .plain"));
  expect(text()).toBe("A");
  expect(request).toHaveBeenCalledTimes(2);
});
