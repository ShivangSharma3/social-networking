// Runs in Node before Next.js embeds public values in the browser bundle.
const { createHash } = require("node:crypto");

function validate(env, targets) {
  const stage = env.APP_ENV ?? "development";
  const deployment = env.VERCEL_ENV;
  if (!["development", "staging", "production"].includes(stage))
    throw Error("Invalid APP_ENV");
  if (env.VERCEL || deployment) {
    const expected = { development: "development", preview: "staging", production: "production" };
    if (expected[deployment] !== stage)
      throw Error("APP_ENV does not match VERCEL_ENV");
  }
  const api = env.NEXT_PUBLIC_API_URL;
  const key = env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY;
  if (Object.keys(env).some(k => /^NEXT_PUBLIC_.*(SECRET|PASSWORD|DATABASE_URL|PRIVATE_KEY|ACCESS_KEY|CURSOR_KEY|TOKEN)/i.test(k)))
    throw Error("Remove sensitive public variables");
  if (env.CLERK_SECRET_KEY && stage !== "development")
    throw Error("This browser client does not need CLERK_SECRET_KEY");
  const fingerprint = key && createHash("sha256").update(key).digest("hex");
  if (stage === "development") {
    if (api && !/^http:\/\/(localhost|127\.0\.0\.1)(:[0-9]{1,5})?$/.test(api))
      throw Error("Development requires a local API");
    if (key && Object.values(targets).some(t => t.clerkKeySha256 === fingerprint))
      throw Error("Hosted Clerk key cannot be used locally");
    if (key && !key.startsWith("pk_test_"))
      throw Error("Development requires a Clerk test key");
    return;
  }

  const target = targets[stage];
  const other = targets[stage === "production" ? "staging" : "production"];
  if (!api || !/^https:\/\/[a-z0-9.-]+\.[a-z]{2,}$/.test(api) ||
      api !== target.api || api === other.api)
    throw Error("Unapproved or shared API origin");
  const prefix = stage === "production" ? "pk_live_" : "pk_test_";
  if (!key?.startsWith(prefix)) throw Error("Wrong Clerk key type");
  if (fingerprint !== target.clerkKeySha256 || fingerprint === other.clerkKeySha256)
    throw Error("Unapproved or shared Clerk key");
}

module.exports = { validate };
