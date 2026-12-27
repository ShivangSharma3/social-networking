import { useEffect, useRef, useState } from "react";
import { ApiError, type Api, type Profile } from "./api";
import PicturePlaceholder from "./PicturePlaceholder";

function SavedPicture({ api, name }: { api: Api; name: string }) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl = "";
    setFailed(false);
    setUrl("");
    api
      .picture(controller.signal)
      .then((blob) => {
        if (controller.signal.aborted) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [api, attempt]);
  if (url && !failed)
    return (
      <img
        className="profile-photo"
        src={url}
        alt="Your profile picture"
        onError={() => setFailed(true)}
      />
    );
  return (
    <>
      <PicturePlaceholder name={name} />
      {failed ? (
        <div role="alert">
          Picture unavailable.{" "}
          <button
            className="plain"
            type="button"
            onClick={() => retry(attempt + 1)}
          >
            Retry
          </button>
        </div>
      ) : (
        <span role="status">Loading picture…</span>
      )}
    </>
  );
}

type Props = {
  api: Api;
  profile: Profile;
  name: string;
  disabled?: boolean;
  onOpen: (open: boolean) => void;
  onSaved: (profile: Profile, message: string) => void;
  onConflict: (latest: Profile) => void;
};

export default function PictureEditor({
  api,
  profile,
  name,
  disabled,
  onOpen,
  onSaved,
  onConflict,
}: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [selection, select] = useState<{ file: File; url: string }>();
  const [ready, setReady] = useState(false);
  const [confirm, ask] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(false);
  useEffect(
    () => () => {
      if (selection) URL.revokeObjectURL(selection.url);
    },
    [selection],
  );

  function reset(message = "") {
    select(undefined);
    setReady(false);
    ask(false);
    onOpen(false);
    setError(message);
    setRefresh(false);
  }
  function choose(file?: File) {
    if (!file) return;
    if (!["image/jpeg", "image/png"].includes(file.type))
      return reset("Choose a JPEG or PNG picture.");
    if (!file.size || file.size > 5 * 1024 * 1024)
      return reset("Choose a nonempty file up to 5 MiB.");
    setError("");
    setReady(false);
    select({ file, url: URL.createObjectURL(file) });
    onOpen(true);
  }

  async function reload() {
    try {
      const latest = await api.read();
      reset();
      onConflict(latest);
    } catch {
      setRefresh(true);
      setError(
        "Could not refresh your profile. Check your connection and retry.",
      );
    }
  }
  async function save() {
    if (disabled || busy || (!confirm && !ready)) return;
    setBusy(true);
    setError("");
    try {
      if (refresh) return await reload();
      const updated = selection
        ? await api.uploadPicture(selection.file, profile.version)
        : await api.removePicture(profile.version);
      reset();
      onSaved(updated, selection ? "Picture saved." : "Picture removed.");
    } catch (e) {
      if (e instanceof ApiError && (e.status === 409 || e.status === 404)) {
        await reload();
      } else if (!(e instanceof ApiError) || e.status >= 500) {
        setRefresh(true);
        setError(
          "Could not confirm the change. Refresh to check the saved picture.",
        );
      } else setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="picture-editor">
      {selection ? (
        <img
          className="profile-photo candidate"
          alt="Preview of selected picture"
          src={selection.url}
          onError={() =>
            reset("This picture could not be opened. Choose another file.")
          }
          onLoad={({ currentTarget: image }) => {
            if (
              image.naturalWidth * image.naturalHeight > 12000000 ||
              Math.max(image.naturalWidth, image.naturalHeight) > 16384
            )
              return reset(
                "Choose a picture up to 12 million pixels and 16,384 pixels per side.",
              );
            setReady(true);
          }}
        />
      ) : profile.has_picture ? (
        <SavedPicture api={api} name={name} />
      ) : (
        <PicturePlaceholder name={name} />
      )}
      <div className="photo-actions">
        {selection || confirm ? (
          <>
            <div className="photo-note">
              {selection
                ? "Preview · Center crop"
                : "Remove your profile picture?"}
            </div>
            <button
              type="button"
              className={confirm ? "danger" : ""}
              disabled={busy || disabled || (!!selection && !ready)}
              onClick={save}
            >
              {busy
                ? refresh
                  ? "Refreshing…"
                  : selection
                    ? "Uploading…"
                    : "Removing…"
                : refresh
                  ? "Refresh profile"
                  : selection
                    ? "Save picture"
                    : "Yes, remove"}
            </button>
            <button
              type="button"
              className="plain"
              disabled={busy}
              onClick={() => reset()}
            >
              Cancel
            </button>
          </>
        ) : (
          <>
            <input
              type="file"
              disabled={disabled}
              hidden
              ref={input}
              aria-label="Choose profile picture"
              accept="image/jpeg,image/png"
              onChange={(e) => {
                const file = e.currentTarget.files?.[0];
                e.currentTarget.value = "";
                choose(file);
              }}
            />
            <button
              type="button"
              className="choose-photo"
              disabled={disabled}
              onClick={() => input.current?.click()}
            >
              <svg
                aria-hidden="true"
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
              >
                <path d="M3 7h4l2-3h6l2 3h4a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z" />
                <circle cx="12" cy="13" r="4" />
              </svg>
              {profile.has_picture ? "Change picture" : "Add picture"}
            </button>
            {profile.has_picture && (
              <button
                type="button"
                className="plain"
                disabled={disabled}
                onClick={() => {
                  setError("");
                  ask(true);
                  onOpen(true);
                }}
              >
                Remove
              </button>
            )}
            <div className="photo-note">JPEG or PNG · Up to 5 MiB</div>
          </>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
