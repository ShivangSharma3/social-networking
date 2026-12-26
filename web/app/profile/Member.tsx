import { useEffect, useState } from "react";
import { SignOutButton, useClerk } from "@clerk/nextjs";
import { createApi, ApiError, type Api, type Profile, toDraft } from "./api";
import ProfileForm from "./ProfileForm";
import Preview from "./Preview";
import "./profile.css";

type Ready = { api: Api; profile: Profile | null; id: string };
export default function Member({
  getToken,
}: {
  getToken: () => Promise<string | null>;
}) {
  const { openUserProfile } = useClerk();
  const [state, setState] = useState<Ready>();
  const [error, setError] = useState("");
  const [attempt, retry] = useState(0);
  const [edit, setEdit] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const api = createApi(getToken, controller.signal);
    async function load() {
      setError("");
      const { id } = await api.provision();
      let profile = null;
      try {
        profile = await api.read();
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 404)) throw e;
      }
      if (!controller.signal.aborted) setState({ api, id, profile });
    }
    load().catch((e) => {
      if (!controller.signal.aborted) setError(e.message);
    });
    return () => controller.abort();
  }, [getToken, attempt]);
  function saved(profile: Profile, message: string) {
    if (!state) return;
    setState({ ...state, profile });
    setEdit(false);
    setNotice(message);
  }
  const profile = state?.profile;
  return (
    <div className="member">
      {!state ? (
        <div className="load" role="status">
          {error || "Loading your profile…"}{" "}
          {error && <button onClick={() => retry(attempt + 1)}>Retry</button>}
        </div>
      ) : !profile || edit ? (
        <ProfileForm api={state.api} profile={profile} onSaved={saved} />
      ) : (
        <div className="profile-grid">
          <div>
            <small>My profile</small>
            <h1>{profile.display_name}</h1>
            <div role="status" className="good">
              {notice}
            </div>
            <dl>
              {[
                ["Username", "@" + profile.username],
                ["Bio", profile.bio],
                ["Location", profile.location],
                ["Website", profile.website],
                ["Date of birth", profile.date_of_birth],
                ["Gender", profile.gender],
              ].map(([title, value]) => (
                <div key={title}>
                  <dt>{title}</dt>
                  <dd>{value || "—"}</dd>
                </div>
              ))}
            </dl>
            <button
              onClick={() => {
                setNotice("");
                setEdit(true);
              }}
            >
              Edit profile
            </button>
          </div>
          <Preview draft={toDraft(profile)} />
        </div>
      )}
      <footer>
        <button className="plain" onClick={() => openUserProfile()}>
          Account security
        </button>
        {state && (
          <details>
            <summary>Account ID</summary>
            <code>{state.id}</code>
          </details>
        )}
        <SignOutButton redirectUrl="/">
          <button className="plain">Sign out ↗</button>
        </SignOutButton>
      </footer>
    </div>
  );
}
