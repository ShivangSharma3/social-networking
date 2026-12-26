export type MemberRow = {
  id: string;
  username: string | null;
  display_name: string | null;
  created_at: string;
  status: string;
  profile_completed: boolean;
};
export type Page = {
  items: MemberRow[];
  has_more: boolean;
  next_cursor: string | null;
};
export type Stats = {
  total: number;
  active: number;
  completed: number;
  pending: number;
};
export type Token = () => Promise<string | null>;
export class AccessError extends Error {}

export async function read<T>(
  getToken: Token,
  path: string,
  signal: AbortSignal,
): Promise<T> {
  const token = await getToken();
  signal.throwIfAborted();
  if (!token) throw new AccessError("Sign in again to continue.");
  const url =
    (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000") +
    "/v1/admin/users" +
    path;
  const response = await fetch(url, {
    signal,
    cache: "no-store",
    headers: { Authorization: "Bearer " + token },
  });
  if (response.status === 403)
    throw new AccessError(
      "An active admin grant and a second factor verified within 15 minutes are required. If your verification expired, sign out and sign back in with MFA.",
    );
  if (response.status === 401)
    throw new AccessError("Your session expired. Sign in again.");
  if (!response.ok)
    throw new Error(
      response.status === 404
        ? "This account is no longer available."
        : "Unable to load the directory. Please retry.",
    );
  return response.json();
}
