// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, test, vi } from "vitest";
import Account from "../app/account";

const auth = vi.hoisted(() => ({
  isLoaded: true,
  isSignedIn: true,
  userId: "A",
  sessionId: "one",
  getToken: async () => "test",
}));
vi.mock("@clerk/nextjs", () => ({
  useAuth: () => auth,
  useClerk: () => ({}),
  SignInButton: () => "Sign in",
  SignOutButton: () => "Sign out",
}));

test("switching accounts and signing out clear private data before pending requests finish", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubEnv("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", "test");
  const container = document.createElement("div");
  const root = createRoot(container);
  const render = () =>
    act(async () => {
      root.render(<Account />);
    });
  let finish;
  const reply = (id) => ({ ok: true, json: async () => ({ id }) });
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(reply("account-A"))
      .mockResolvedValueOnce({ ok: false, status: 404, json: async () => ({}) })
      .mockResolvedValueOnce(reply("account-B"))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finish = resolve;
          }),
      )
      .mockResolvedValueOnce(reply("account-C"))
      .mockResolvedValueOnce({
        ok: false,
        status: 404,
        json: async () => ({}),
      }),
  );
  try {
    await render();
    expect(container.textContent).toContain("account-A");
    Object.assign(auth, { userId: "B", sessionId: "two" });
    await render();
    expect(container.textContent).not.toContain("account-A");
    Object.assign(auth, { userId: "C", sessionId: "three" });
    await render();
    await act(async () => {
      finish(reply("account-B"));
    });
    expect(container.textContent).toContain("account-C");
    expect(container.textContent).not.toContain("account-B");
    auth.isSignedIn = false;
    await render();
    expect(container.textContent).toBe("Sign in");
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  }
});
