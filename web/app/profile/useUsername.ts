import { useEffect, useState } from "react";
import type { Api } from "./api";

export function useUsername(api: Api, raw: string) {
  const [attempt, retry] = useState(0);
  const name = raw.trim().toLowerCase();
  const [result, setResult] = useState<{
    name: string;
    message: string;
    available: boolean;
    failed?: boolean;
  }>({
    name: "",
    message: "",
    available: false,
  });
  const valid =
    /^[a-z0-9_]{3,30}$/.test(name) &&
    !["admin", "support", "api", "settings"].includes(name);
  useEffect(() => {
    if (!valid) return;
    setResult({ name: "", message: "", available: false });
    const control = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const { available } = await api.available(name, control.signal);
        if (!control.signal.aborted)
          setResult({
            name,
            available,
            message: available
              ? "Username available"
              : "Username taken. Try another.",
          });
      } catch (e) {
        if (!control.signal.aborted)
          setResult({
            name,
            available: false,
            failed: true,
            message: e instanceof Error ? e.message : "Check failed.",
          });
      }
    }, 400);
    return () => {
      clearTimeout(timer);
      control.abort();
    };
  }, [name, valid, api, attempt]);
  if (!name)
    return {
      message: "3–30 letters, numbers or underscores.",
      available: false,
    };
  if (!valid)
    return {
      message:
        "Choose a non-reserved name with 3–30 letters, numbers or underscores.",
      available: false,
    };
  return result.name === name
    ? {
        ...result,
        retry: result.failed ? () => retry((n) => n + 1) : undefined,
      }
    : { message: "Checking availability…", available: false };
}
