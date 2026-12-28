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
  expect(q("input[type=file]")).toBeNull();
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
  expect(q("article img")).toBeNull();
  expect(q("input[type=file]").accept).toBe("image/jpeg,image/png");
  await click(q(".profile-grid button"));
  await type("display_name", "Kim Lee");
  expect(text()).toBe("KL");
  await click(q(".actions .plain"));
  expect(text()).toBe("A");
  expect(request).toHaveBeenCalledTimes(2);
});

const withPicture = { ...profile, version: 2, has_picture: true };
const webp = () => ({
  ok: true,
  headers: new Headers({ "Content-Type": "image/webp" }),
  blob: async () => new Blob(["processed"], { type: "image/webp" }),
});
function mockUrls() {
  let id = 0;
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = vi.fn(() => "blob:picture-" + ++id);
      static revokeObjectURL = vi.fn();
    },
  );
}
const photoButton = (label) =>
  Array.from(host.querySelectorAll(".picture-editor button")).find(
    (b) => b.textContent === label,
  );
async function choose(type = "image/png", width = 500, height = 400) {
  const el = q("input[type=file]");
  Object.defineProperty(el, "files", {
    configurable: true,
    value: [new File(["bytes"], "private.png", { type })],
  });
  await act(async () =>
    el.dispatchEvent(new Event("change", { bubbles: true })),
  );
  const image = q(".candidate");
  if (!image) return;
  expect(photoButton("Save picture").disabled).toBe(true);
  Object.defineProperties(image, {
    naturalWidth: { value: width },
    naturalHeight: { value: height },
  });
  await act(async () => image.dispatchEvent(new Event("load")));
}
test("local preview, multipart upload, private read and confirmed removal", async () => {
  mockUrls();
  await mount();
  await choose();
  expect(q(".candidate").src).toBe("blob:picture-1");
  await click(photoButton("Cancel"));
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:picture-1");
  await choose();
  expect(request).toHaveBeenCalledTimes(2);
  request
    .mockResolvedValueOnce(reply(withPicture))
    .mockResolvedValueOnce(webp());
  await click(photoButton("Save picture"));
  const [, put] = request.mock.calls[2];
  expect(put.method).toBe("PUT");
  expect(put.body).toBeInstanceOf(FormData);
  expect(put.body.get("file").name).toBe("avatar.png");
  expect(put.body.get("version")).toBe("1");
  expect(put.headers).toEqual({ Authorization: "Bearer test" });
  const [url, get] = request.mock.calls[3];
  expect(url).toMatch(/\/me\/profile\/picture$/);
  expect(get).toMatchObject({
    method: "GET",
    cache: "no-store",
    headers: { Authorization: "Bearer test" },
  });
  expect(q("article img").src).toBe("blob:picture-3");
  await click(photoButton("Remove"));
  await click(photoButton("Cancel"));
  expect(request).toHaveBeenCalledTimes(4);
  await click(photoButton("Remove"));
  request.mockResolvedValueOnce(reply({ ...profile, version: 3 }));
  await click(photoButton("Yes, remove"));
  expect(request.mock.calls.at(-1)[0]).toContain("picture?version=2");
  expect(request.mock.calls.at(-1)[1].method).toBe("DELETE");
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:picture-3");
  expect(q("article img")).toBeNull();
});
test("picture changes keep unsaved text and advance its version", async () => {
  mockUrls();
  await mount();
  await click(q(".profile-grid button"));
  await type("bio", "unsaved");
  await choose("image/jpeg");
  expect(q("[type=submit]").disabled).toBe(true);
  request
    .mockResolvedValueOnce(reply(withPicture))
    .mockResolvedValueOnce(webp());
  await click(photoButton("Save picture"));
  expect(q("#bio").value).toBe("unsaved");
  request
    .mockResolvedValueOnce(
      reply({ ...withPicture, bio: "unsaved", version: 3 }),
    )
    .mockResolvedValueOnce(webp());
  await click(q("[type=submit]"));
  expect(JSON.parse(request.mock.calls.at(-2)[1].body)).toEqual({
    bio: "unsaved",
    version: 2,
  });
});
test("reject unsupported and excessive dimensions locally", async () => {
  mockUrls();
  await mount();
  await choose("image/gif");
  expect(host.textContent).toContain("Choose a JPEG");
  await choose("image/png", 4000, 4000);
  expect(host.textContent).toContain("12 million");
  expect(request).toHaveBeenCalledTimes(2);
});
test.each([409, 503])(
  "reconcile %i without replaying a write",
  async (status) => {
    mockUrls();
    await mount();
    await choose();
    request
      .mockResolvedValueOnce(reply({}, status))
      .mockResolvedValueOnce(reply({ ...profile, version: 3 }));
    await click(photoButton("Save picture"));
    if (status === 503) await click(photoButton("Refresh profile"));
    expect(request.mock.calls.map(([, opts]) => opts.method)).toEqual([
      "PUT",
      "GET",
      "PUT",
      "GET",
    ]);
    expect(host.textContent).toContain("Profile refreshed");
    expect(q(".candidate")).toBeNull();
  },
);
test("unmount cancels a private read and a late response cannot cross sessions", async () => {
  mockUrls();
  let resolve;
  request
    .mockResolvedValueOnce(reply({ id: "id1" }))
    .mockResolvedValueOnce(reply(withPicture))
    .mockReturnValueOnce(
      new Promise((r) => {
        resolve = r;
      }),
    );
  await act(async () =>
    root.render(<Member key="first" getToken={getToken} />),
  );
  const signal = request.mock.calls.at(-1)[1].signal;
  await act(async () => root.render(null));
  expect(signal.aborted).toBe(true);
  await mount(reply({ ...profile, display_name: "Bob" }));
  await act(async () => resolve(webp()));
  expect(host.textContent).toContain("Bob");
  expect(URL.createObjectURL).not.toHaveBeenCalled();
});

test("retry a rejected image response, then replace and release both old URLs", async () => {
  mockUrls();
  request
    .mockResolvedValueOnce(reply({ id: "id1" }))
    .mockResolvedValueOnce(reply(withPicture))
    .mockResolvedValueOnce({
      ok: true,
      headers: new Headers({ "Content-Type": "text/html" }),
    });
  await act(async () => root.render(<Member getToken={getToken} />));
  expect(q("article img")).toBeNull();
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  request.mockResolvedValueOnce(webp());
  await click(photoButton("Retry"));
  expect(q("article img").src).toBe("blob:picture-1");
  await choose("image/jpeg");
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:picture-1");
  let finish;
  request
    .mockReturnValueOnce(
      new Promise((r) => {
        finish = r;
      }),
    )
    .mockResolvedValueOnce(webp());
  await click(photoButton("Save picture"));
  expect(photoButton("Uploading…").disabled).toBe(true);
  expect(photoButton("Cancel").disabled).toBe(true);
  expect(request.mock.calls.at(-1)[1].body.get("version")).toBe("2");
  await act(async () => finish(reply({ ...withPicture, version: 3 })));
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:picture-2");
  expect(q("article img").src).toBe("blob:picture-3");
  await act(async () => root.render(null));
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:picture-3");
});

test("a denied save clears the private draft and restoration reloads saved data", async () => {
  await mount();
  await click(q(".profile-grid button"));
  await type("bio", "sensitive draft");
  request.mockResolvedValueOnce(reply({}, 403));
  await click(q("[type=submit]"));
  expect(q("form")).toBeNull();
  expect(q(".profile-grid")).toBeNull();
  expect(host.textContent).not.toContain("Alice");
  expect(host.textContent).not.toContain("id1");
  expect(host.textContent).toContain("access is restricted");
  expect(host.textContent).toContain("Sign out");
  request
    .mockResolvedValueOnce(reply({ id: "id1" }))
    .mockResolvedValueOnce(reply(profile));
  await click(q(".load button"));
  expect(q("h1").textContent).toBe("Alice");
});

test("a suspended member loses an open draft and can recheck after restoration", async () => {
  await mount();
  await click(q(".profile-grid button"));
  await type("bio", "private draft");
  request.mockResolvedValueOnce(
    reply({ error: { code: "ACCOUNT_SUSPENDED" } }, 403),
  );
  await act(async () => document.dispatchEvent(new Event("visibilitychange")));
  expect(request.mock.calls.at(-1)[0]).toMatch(/\/v1\/me$/);
  expect(host.textContent).toContain("Account suspended");
  expect(host.textContent).not.toContain("Alice");
  expect(q("form")).toBeNull();
  request
    .mockResolvedValueOnce(reply({ id: "id1" }))
    .mockResolvedValueOnce(reply(profile));
  await click(q(".load button"));
  expect(host.textContent).toContain("Alice");
  expect(host.textContent).not.toContain("private draft");
});

test("expired session clears the profile and refreshes the token without replaying a save", async () => {
  const token = vi.fn().mockResolvedValue("test");
  request
    .mockResolvedValueOnce(reply({ id: "id1" }))
    .mockResolvedValueOnce(reply(profile));
  await act(async () => root.render(<Member getToken={token} />));
  await click(q(".profile-grid button"));
  await type("bio", "expired draft");
  request.mockResolvedValueOnce(reply({}, 401));
  await click(q("[type=submit]"));
  expect(host.textContent).toContain("Session expired");
  expect(q("form")).toBeNull();
  request
    .mockResolvedValueOnce(reply({ id: "id1" }))
    .mockResolvedValueOnce(reply(profile));
  await click(q(".load button"));
  expect(token).toHaveBeenCalledWith({ skipCache: true });
  expect(
    request.mock.calls.filter(([, opts]) => opts.method === "PATCH"),
  ).toHaveLength(1);
  expect(host.textContent).toContain("Alice");
});

test("connection loss warns without erasing a draft, then checks access again", async () => {
  await mount();
  await click(q(".profile-grid button"));
  await type("bio", "draft to keep");
  request
    .mockRejectedValueOnce(new Error("network down"))
    .mockResolvedValueOnce(reply({ id: "id1" }));
  await act(async () => window.dispatchEvent(new Event("online")));
  expect(host.textContent).toContain("Connection interrupted");
  await act(async () => window.dispatchEvent(new Event("online")));
  expect(host.textContent).not.toContain("Connection interrupted");
  expect(q("#bio").value).toBe("draft to keep");
});

test("a visible idle profile rechecks suspension without a user action", async () => {
  vi.useFakeTimers();
  await mount();
  request.mockResolvedValueOnce(
    reply({ error: { code: "ACCOUNT_SUSPENDED" } }, 403),
  );
  await act(async () => vi.advanceTimersByTimeAsync(60000));
  expect(host.textContent).toContain("Account suspended");
  expect(host.textContent).not.toContain("Alice");
});
