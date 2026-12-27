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
      import Account from "./app/account";
      const root=createRoot(document.getElementById("root"));
      window.login=(name,token)=>{
        window.session={isLoaded:true,isSignedIn:!!name,userId:name,sessionId:"s_"+name,getToken:async()=>token};
        root.render(<Account/>);
      };
    `,
      resolveDir: path.resolve("../web"),
      loader: "tsx",
    },
    bundle: true,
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
      page.evaluate(([n, t]) => window.login(n, t), [name, tokens[name]]);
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
      await login(null);
      const headers = { Authorization: "Bearer " + tokens.moderator };
      const member = await page.request.get(base + "/v1/me", {
        headers: { Authorization: "Bearer " + tokens.alice },
      });
      assert.equal(member.status(), 200);
      const url = base + "/v1/admin/users/" + (await member.json()).id + "/picture";
      const status = await page.request.get(url + "/status", { headers });
      assert.equal(status.status(), 200);
      const { has_picture, version } = await status.json();
      assert.equal(has_picture, true);
      const removal = await page.request.post(url + "/removal", {
        headers,
        data: { version, reason: "Test request 38" },
      });
      assert.equal(removal.status(), 200);
      await login("alice");
      await button("Add picture").waitFor();
      await login("bob");
      assert.equal(await saved(), second);
      await button("Remove").click();
      await button("Yes, remove").click();
      await button("Add picture").waitFor();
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
