import { useState } from "react";
import {
  ApiError,
  changes,
  labels,
  toDraft,
  type Api,
  type Field,
  type Profile,
} from "./api";
import PictureEditor from "./PictureEditor";
import Preview from "./Preview";
import Review from "./Review";
import { useUsername } from "./useUsername";

type Props = {
  api: Api;
  profile: Profile | null;
  onSaved: (p: Profile, message: string) => void;
};
export default function ProfileForm({ api, profile, onSaved }: Props) {
  const [base, setBase] = useState(profile);
  const [draft, setDraft] = useState(() => toDraft(profile));
  const [pictureNotice, setPictureNotice] = useState("");
  const [pictureOpen, setPictureOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [latest, setLatest] = useState<Profile>();
  const check = useUsername(api, base ? "" : draft.username);
  const delta = changes(draft, base);
  const [taken, setTaken] = useState("");
  const rejected = !!taken && taken === draft.username;
  const disabled =
    busy ||
    pictureOpen ||
    !Object.keys(delta).length ||
    !draft.display_name.trim() ||
    (!base && (rejected || !check.available));
  function bind(key: Field) {
    return {
      id: key,
      name: key,
      value: draft[key],
      onChange: (
        e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
      ) => {
        let value = e.target.value;
        if (key === "username") {
          value = value.toLowerCase().trim();
          setTaken("");
        }
        setDraft({ ...draft, [key]: value });
        setError("");
      },
    };
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (disabled) return;

    setBusy(true);
    setError("");
    try {
      const saved = await api.save(delta, base);
      onSaved(saved, base ? "Changes saved." : "Profile created.");
    } catch (ex) {
      if (ex instanceof ApiError && ex.code === "USERNAME_TAKEN") {
        setTaken(draft.username);
        return;
      }
      if (
        ex instanceof ApiError &&
        ["PROFILE_VERSION_CONFLICT", "PROFILE_EXISTS"].includes(ex.code)
      ) {
        try {
          setLatest(await api.read());
        } catch {
          setError(
            "Could not load the latest profile. Your draft is safe here. Retry saving.",
          );
        }
      } else
        setError(
          ex instanceof Error ? ex.message : "Save failed. Please retry.",
        );
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="profile-grid">
      <div>
        <small>{base ? "My profile" : "Getting started"}</small>
        <h1>{base ? "Edit profile" : "Create your profile"}</h1>
        {latest ? (
          <Review
            original={base}
            latest={latest}
            draft={draft}
            apply={(next) => {
              setBase(latest);
              setDraft(next);
              setLatest(undefined);
            }}
          />
        ) : (
          <form onSubmit={submit}>
            <p className="intro">
              {base
                ? "Update your details below. Your username stays the same."
                : "Start with a name and username. Everything else is optional."}
            </p>
            <fieldset disabled={busy}>
              <div className="pair">
                <div>
                  <label htmlFor="display_name">Display name</label>
                  <input
                    {...bind("display_name")}
                    placeholder="Your name"
                    autoComplete="name"
                    maxLength={80}
                    required
                  />
                </div>
                <div>
                  <label htmlFor="username">Username</label>
                  <div className="handle">
                    <span>@</span>
                    <input
                      {...bind("username")}
                      placeholder="username"
                      autoCapitalize="none"
                      spellCheck={false}
                      maxLength={30}
                      pattern="[a-z0-9_]{3,30}"
                      required
                      disabled={!!base}
                      aria-describedby={base ? undefined : "availability"}
                    />
                  </div>
                </div>
              </div>
              {!base && (
                <div
                  id="availability"
                  className={
                    "hint " + (check.available && !rejected ? "good" : "")
                  }
                  role="status"
                >
                  {rejected ? "Username taken. Try another." : check.message}
                  {"retry" in check && check.retry && (
                    <button
                      className="plain"
                      type="button"
                      onClick={check.retry}
                    >
                      Retry check
                    </button>
                  )}
                </div>
              )}
              {draft.display_name && !draft.display_name.trim() && (
                <p role="alert">Enter a display name.</p>
              )}
              <div className="bio-label">
                <label htmlFor="bio">Bio</label>
                <span>{draft.bio.length} / 500</span>
              </div>
              <textarea
                {...bind("bio")}
                rows={3}
                placeholder="A little about you…"
                maxLength={500}
              />
              <div className="pair">
                {(
                  ["location", "website", "date_of_birth", "gender"] as const
                ).map((k) => (
                  <div key={k}>
                    <label htmlFor={k}>{labels[k]}</label>
                    <input
                      {...bind(k)}
                      type={
                        k === "date_of_birth"
                          ? "date"
                          : k === "website"
                            ? "url"
                            : "text"
                      }
                      max={
                        k === "date_of_birth"
                          ? new Date().toISOString().slice(0, 10)
                          : undefined
                      }
                      maxLength={
                        {
                          location: 100,
                          website: 2048,
                          gender: 40,
                          date_of_birth: 10,
                        }[k]
                      }
                      placeholder={
                        {
                          location: "City or region",
                          website: "https://",
                          gender: "How you identify",
                          date_of_birth: "",
                        }[k]
                      }
                    />
                  </div>
                ))}
              </div>
              {error && <p role="alert">{error}</p>}
              <div className="actions">
                <button type="submit" disabled={disabled}>
                  {busy ? "Saving…" : base ? "Save changes" : "Create profile"}{" "}
                  <span aria-hidden>→</span>
                </button>
                {base && (
                  <button
                    type="button"
                    className="plain"
                    disabled={pictureOpen}
                    onClick={() => onSaved(base, "")}
                  >
                    Cancel
                  </button>
                )}
              </div>
            </fieldset>
          </form>
        )}
      </div>
      <Preview draft={draft} live>
        {base ? (
          <>
            {" "}
            <PictureEditor
              key={(latest ?? base).version}
              api={api}
              profile={latest ?? base}
              name={draft.display_name}
              disabled={busy || !!latest}
              onOpen={(open) => {
                setPictureOpen(open);
                setPictureNotice("");
              }}
              onSaved={(updated, message) => {
                setPictureNotice(message);
                setBase(updated);
                setPictureOpen(false);
                setError("");
              }}
              onConflict={(updated) => {
                setPictureOpen(false);
                setLatest(updated);
              }}
            />
            <div className="photo-note" role="status">
              {pictureNotice || "Picture changes save separately."}
            </div>
          </>
        ) : undefined}
      </Preview>
    </div>
  );
}
