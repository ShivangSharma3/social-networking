import { createHash } from "node:crypto";
import { expect, test } from "vitest";
import config from "../environment.cjs";

const staging = {
  APP_ENV: "staging", VERCEL_ENV: "preview",
  NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: "pk_test_" + "fixture",
  NEXT_PUBLIC_API_URL: "https://api.staging.example.org",
};
const production = {
  APP_ENV: "production", VERCEL_ENV: "production",
  NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: "pk_live_" + "fixture",
  NEXT_PUBLIC_API_URL: "https://api.example.org",
};
const target = env => ({
  api: env.NEXT_PUBLIC_API_URL,
  clerkKeySha256: createHash("sha256").update(env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY).digest("hex"),
  allDeploymentsProtected: true,
});
const targets = { staging: target(staging), production: target(production) };

test("local, isolated preview and production are accepted", () => {
  for (const env of [{}, staging, production])
    expect(() => config.validate(env, targets)).not.toThrow();
});
test.each([
  { VERCEL_ENV: "preview", APP_ENV: "production" },
  { VERCEL_ENV: "production" },
  { NEXT_PUBLIC_API_URL: production.NEXT_PUBLIC_API_URL },
  { NEXT_PUBLIC_API_URL: undefined },
  { NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: production.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY },
  { NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: "pk_test_" + "another" },
  { NEXT_PUBLIC_CLERK_SECRET_KEY: "private" },
  { CLERK_SECRET_KEY: "private" },
])("rejects mismatched or unsafe preview settings %#", overrides => {
  expect(() => config.validate({ ...staging, ...overrides }, targets)).toThrow();
});
test("no fallback to development, unapproved or shared resources", () => {
  expect(() => config.validate({ VERCEL: "1" }, targets)).toThrow();
  expect(() => config.validate({ NEXT_PUBLIC_API_URL: production.NEXT_PUBLIC_API_URL }, targets)).toThrow();
  expect(() => config.validate(staging, { staging: {}, production: {} })).toThrow();
  expect(() => config.validate(staging, { ...targets, production: targets.staging })).toThrow();
});

test("development cannot reuse the staging Clerk application", () => {
  const local = { NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY: staging.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY };
  expect(() => config.validate(local, targets)).toThrow();
});
