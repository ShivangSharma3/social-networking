export const editable = [
  "display_name",
  "bio",
  "location",
  "website",
  "date_of_birth",
  "gender",
] as const;
export type Field = (typeof editable)[number] | "username";
export type Draft = Record<Field, string>;
export type Profile = {
  username: string;
  display_name: string;
  readonly has_picture: boolean;
  version: number;
} & Record<Exclude<Field, "username" | "display_name">, string | null>;
export const labels: Record<Field, string> = {
  username: "Username",
  display_name: "Display name",
  bio: "Bio",
  location: "Location",
  website: "Website",
  date_of_birth: "Date of birth",
  gender: "Gender",
};
export function toDraft(profile?: Profile | null): Draft {
  return Object.fromEntries(
    ["username", ...editable].map((k) => [k, profile?.[k as Field] ?? ""]),
  ) as Draft;
}
export function changes(draft: Draft, base: Profile | null) {
  const previous = toDraft(base);
  const fields = base ? editable : (["username", ...editable] as const);
  return Object.fromEntries(
    fields
      .filter((k) => draft[k].trim() !== previous[k])
      .map((k) => [k, draft[k].trim() || null]),
  );
}
export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}
export function createApi(
  getToken: () => Promise<string | null>,
  session: AbortSignal,
  onDenied?: (error: ApiError) => void,
) {
  async function request<T>(
    path: string,
    method = "GET",
    body?: object,
    signal = session,
    binary = false,
  ): Promise<T> {
    const token = await getToken();
    session.throwIfAborted();
    if (!token) {
      const error = new ApiError(
        401,
        "INVALID_SESSION",
        "Your session expired. Sign in again.",
      );
      onDenied?.(error);
      throw error;
    }
    signal.throwIfAborted();
    const multipart = body instanceof FormData;
    const response = await fetch(
      (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000") +
        "/v1" +
        path,
      {
        method,
        signal:
          signal === session ? session : AbortSignal.any([signal, session]),
        cache: "no-store",
        headers: {
          Authorization: "Bearer " + token,
          ...(body && !multipart ? { "Content-Type": "application/json" } : {}),
        },
        body: multipart ? body : body ? JSON.stringify(body) : undefined,
      },
    );
    session.throwIfAborted();
    signal.throwIfAborted();
    if (response.status === 401 || response.status === 403) {
      const data = await response.json().catch(() => null);
      session.throwIfAborted();
      const error = new ApiError(
        response.status,
        data?.error?.code || "",
        response.status === 401
          ? "Session expired. Sign in again."
          : "Account access denied.",
      );
      onDenied?.(error);
      throw error;
    }
    if (binary && response.ok) {
      if (response.headers.get("Content-Type")?.split(";")[0] !== "image/webp")
        throw new Error("Unexpected picture format.");
      const blob = await response.blob();
      session.throwIfAborted();
      signal.throwIfAborted();
      return blob as T;
    }
    const data = await response.json().catch(() => null);
    session.throwIfAborted();
    if (!response.ok) {
      const validation = data?.detail?.[0];
      const field = labels[validation?.loc?.[1] as Field];
      const message =
        response.status === 401
          ? "Session expired. Sign in again."
          : response.status === 403
            ? "Account access denied."
            : response.status === 429
              ? "Too many requests. Try again in " +
                (response.headers.get("Retry-After") || 60) +
                " seconds."
              : field
                ? field + " — " + validation.msg
                : data?.error?.message ||
                  "Could not complete your request. Please retry.";
      throw new ApiError(response.status, data?.error?.code || "", message);
    }
    if (!data) throw new Error("No response received. Please retry.");
    return data;
  }
  return {
    picture: (signal: AbortSignal) =>
      request<Blob>("/me/profile/picture", "GET", undefined, signal, true),
    uploadPicture(file: File, version: number) {
      const form = new FormData();
      form.append(
        "file",
        file,
        file.type === "image/png" ? "avatar.png" : "avatar.jpg",
      );
      form.append("version", String(version));
      return request<Profile>("/me/profile/picture", "PUT", form);
    },
    removePicture: (version: number) =>
      request<Profile>("/me/profile/picture?version=" + version, "DELETE"),
    checkAccount: () => request<{ id: string }>("/me"),
    provision: () => request<{ id: string }>("/me", "PUT"),
    read: () => request<Profile>("/me/profile"),
    available: (name: string, signal: AbortSignal) =>
      request<{ available: boolean }>(
        "/usernames/" + encodeURIComponent(name) + "/availability",
        "GET",
        undefined,
        signal,
      ),
    save: (fields: object, base: Profile | null) =>
      request<Profile>(
        "/me/profile",
        base ? "PATCH" : "POST",
        base ? { ...fields, version: base.version } : fields,
      ),
  };
}
export type Api = ReturnType<typeof createApi>;
