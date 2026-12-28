// Optional local check. Bundle a test entry point without changing the Next.js app.
const { chromium } = require("playwright-core");
const { build } = require("esbuild");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { tokens, base, origin, tmp } = JSON.parse(fs.readFileSync(0, "utf8"));

async function main() {
  const result = await build({
    stdin: {
      contents: `
      import {createRoot} from "react-dom/client";
      import "./app/style.css";
      import Account from "./app/account";
      import Staff from "../../network-admin/app/account";
      const root=createRoot(document.getElementById("root"));
      window.login=(name,token,fresh)=>{
        window.currentToken=token; window.freshToken=fresh;
        window.session={isLoaded:true,isSignedIn:!!name,userId:name,sessionId:"s_"+name,getToken:async()=>window.currentToken};
        root.render((name==="moderator"||name==="stale"||name==="staffBob") ? <Staff/> : <Account/>);
      };
    `,
      resolveDir: path.resolve("../web"),
      loader: "tsx",
    },
    bundle: true,
    alias: { react: path.resolve("../web/node_modules/react") },
    write: false,
    outdir: tmp,
    jsx: "automatic",
    define: {
      "process.env.NEXT_PUBLIC_API_URL": JSON.stringify(base),
      "process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY": '"test"',
      "process.env.NODE_ENV": '"production"',
    },
    plugins: [
      {
        name: "fixture",
        setup(b) {
          b.onResolve({ filter: /^@clerk\/nextjs$/ }, () => ({
            path: "clerk",
            namespace: "test",
          }));
          b.onLoad({ filter: /.*/, namespace: "test" }, () => ({
            contents: `
        export const useReverification=fn=>async(...args)=>{
          const first=await fn(...args);
          if(first?.clerk_error?.metadata?.reverification?.level!=="second_factor")return first;
          window.currentToken=window.freshToken;
          return fn(...args);
        };
        export const useAuth=()=>window.session;
        export const useClerk=()=>({});
        export const SignInButton=()=>"Sign in";
        export const SignOutButton=({children})=>children;`,
          }));
        },
      },
    ],
  });
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(6500);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(origin);
    for (const output of result.outputFiles) {
      if (output.path.endsWith(".css"))
        await page.addStyleTag({ content: output.text });
      else await page.addScriptTag({ content: output.text });
    }
    const login = (name) =>
      page.evaluate(
        ([n, t, f]) => window.login(n, t, f),
        [name, tokens[name], tokens.moderator],
      );
    const button = (name) => page.getByRole("button", { name, exact: true });
    const choose = (name) =>
      page
        .locator("input[type=file]")
        .setInputFiles(path.join(tmp, name + ".jpg"));
    const saved = async () => {
      const img = page.getByAltText("Your profile picture");
      await img.waitFor();
      return img.evaluate(async (el) => {
        await el.decode();
        if (el.naturalWidth !== 512 || !el.src.startsWith("blob:"))
          throw Error("Unexpected saved picture");
        const bytes = await (await fetch(el.src)).arrayBuffer();
        return Array.from(
          new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)),
        ).join(",");
      });
    };
    const upload = async (name) => {
      await choose(name);
      await button("Save picture").click();
      await page.getByText("Picture saved.", { exact: true }).waitFor();
      return saved();
    };
    try {
      await login("alice");
      await choose("alice");
      await page.getByAltText("Preview of selected picture").waitFor();
      await login("");
      await page.getByText("Sign in", { exact: true }).waitFor();
      assert.equal(await page.locator("img").count(), 0);
      await login("alice");
      const first = await upload("alice");
      await login("bob");
      await button("Add picture").waitFor();
      assert.equal(await page.locator("img").count(), 0);
      const second = await upload("bob");
      assert.notEqual(first, second);
      await login("alice");
      await page.getByRole("heading", { name: "Alice", level: 1 }).waitFor();
      assert.equal(await saved(), first);
      assert.equal(await upload("bob"), second);
      await page.setViewportSize({ width: 375, height: 812 });
      const fits = async () =>
        assert.ok(
          await page.evaluate(
            () =>
              document.documentElement.scrollWidth <= innerWidth &&
              [...document.querySelectorAll("dialog[open]")].every(
                (d) => d.scrollWidth <= d.clientWidth + 1,
              ),
          ),
          "Horizontal overflow at 375px",
        );
      await fits();
      await login("stale");
      await page.getByText(/Verify your second factor/).waitFor();
      assert.equal(await button("View alice").count(), 0);
      await button("Check access again").click();
      const view = button("View alice");
      await view.focus();
      await fits();
      await page.keyboard.press("Enter");
      await button("Suspend account").waitFor();
      await fits();
      await page.keyboard.press("Escape");
      await page.getByRole("dialog").waitFor({ state: "hidden" });
      assert.ok(await view.evaluate((el) => el === document.activeElement));
      console.log(
        "Verified stale MFA, simulated Clerk recovery, keyboard focus and narrow screens",
      );
      for (const [action, roles] of [
        ["Grant", "auditor"],
        ["Revoke", "none"],
      ]) {
        await button("View alice").click();
        await button(action + " auditor").click();
        await page
          .getByRole("textbox", { name: "Reason for role change" })
          .fill("Case 46");
        await button("Confirm " + action.toLowerCase()).click();
        await page.getByText("Assigned roles are now " + roles + ".").waitFor();
      }
      console.log("Owner granted and revoked Auditor through the staff portal");
      await button("Audit history").click();
      await page.getByLabel("Action", { exact: true }).fill("role.revoke");
      await button("Apply filters").click();
      await fits();
      await page
        .getByRole("button", { name: /Inspect role.revoke/ })
        .first()
        .click();
      await page.getByText("Case 46", { exact: true }).waitFor();
      await fits();
      await page.keyboard.press("Escape");
      await page.getByRole("dialog").waitFor({ state: "hidden" });
      await page.waitForFunction(() =>
        document.activeElement
          ?.getAttribute("aria-label")
          ?.startsWith("Inspect role.revoke"),
      );
      await page.getByLabel("Action", { exact: true }).fill("audit.detail");
      await button("Apply filters").click();
      await page
        .getByRole("button", { name: /Inspect audit.detail/ })
        .first()
        .waitFor();
      await button("User directory").click();
      console.log(
        "Chrome verified filtered event detail and audit of the read",
      );
      const changeStatus = async (label, outcome) => {
        await login("moderator");
        await button("View alice").click();
        await button(label + " account").click();
        await page
          .getByRole("textbox", { name: "Reason for the audit log" })
          .fill("Case 45");
        await button("Review change").click();
        await button("Confirm " + label.toLowerCase()).click();
        await page.getByText("is now " + outcome + ".").waitFor();
      };
      await changeStatus("Suspend", "suspended");
      await login("alice");
      await page.getByText(/Account access is restricted/).waitFor();
      assert.equal(await page.locator("img").count(), 0);
      await fits();
      await changeStatus("Restore", "active");
      await login("alice");
      assert.equal(await saved(), second);
      console.log(
        "Chrome passed staff suspension, member denial and restoration with the same session",
      );
      await login("moderator");
      await button("View alice").click();
      await button("Check picture status").click();
      await page
        .getByRole("textbox", { name: "Moderation reason" })
        .fill("Test request 38");
      await button("Remove picture").click();
      await button("Confirm removal").click();
      await page
        .getByText("Picture removed and logged.", { exact: true })
        .waitFor();
      await login("alice");
      await button("Add picture").waitFor();
      await login("bob");
      assert.equal(await saved(), second);
      await button("Remove").click();
      await button("Yes, remove").click();
      await button("Add picture").waitFor();
      // A second staff session changes Bob's permissions while his tab remains open.
      const account = await fetch(base + "/v1/me", {
        headers: { Authorization: "Bearer " + tokens.bob },
      });
      const bob = (await account.json()).id;
      const assign = async (action, version) => {
        const response = await fetch(
          base + "/v1/admin/users/" + bob + "/roles/" + action,
          {
            method: "POST",
            headers: {
              Authorization: "Bearer " + tokens.moderator,
              "Content-Type": "application/json",
            },
            body: JSON.stringify({
              role: "auditor",
              version,
              reason: "Session recovery test",
            }),
          },
        );
        assert.equal(response.status, 200);
        return (await response.json()).access_version;
      };
      const version = await assign("grant", 1);
      tokens.staffBob = tokens.bob;
      await login("staffBob");
      await page.getByRole("heading", { name: "Audit history" }).waitFor();
      await page
        .getByRole("button", { name: /Inspect / })
        .first()
        .click();
      await button("Close detail").waitFor();
      await assign("revoke", version);
      await page.evaluate(() =>
        document.dispatchEvent(new Event("visibilitychange")),
      );
      await page.getByRole("heading", { name: "Access unavailable" }).waitFor();
      assert.equal(await page.locator("dialog,article").count(), 0);
      console.log(
        "Revoking Auditor cleared an open detail on the next visibility check",
      );
      assert.deepEqual(errors, []);
      console.log(
        "Chrome passed preview sign-out, distinct members, replacement, moderation and owner removal",
      );
    } catch (error) {
      console.error(await page.locator("body").innerText(), errors);
      throw error;
    }
  } finally {
    await browser.close();
  }
}
main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
