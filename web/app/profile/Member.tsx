import { useEffect, useState } from "react";
import { SignOutButton, useClerk } from "@clerk/nextjs";
import { createApi, ApiError, type Api, type Profile, toDraft } from "./api";
import MemberRecovery, { type Failure } from "./MemberRecovery";
import ProfileForm from "./ProfileForm";
import PictureEditor from "./PictureEditor";
import Preview from "./Preview";
import "./profile.css";

type Ready = { api: Api; profile: Profile | null; id: string };
export default function Member({
  getToken,
}: {
  getToken: (options?: { skipCache: boolean }) => Promise<string | null>;
}) {
  const { openUserProfile } = useClerk();
  const [state, setState] = useState<Ready>();
  const [error, setError] = useState<Failure>();
  const [offline, setOffline] = useState(false);
  const [attempt, retry] = useState(0);
  const [pictureOpen, setPictureOpen] = useState(false);
  const [edit, setEdit] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    function lock(failure: Failure) {
      controller.abort();
      setState(undefined);
      setEdit(false);
      setPictureOpen(false);
      setNotice("");
      setOffline(false);
      setError(failure);
    }
    let fresh = attempt > 0;
    const api = createApi(
      () => {
        if (!fresh) return getToken();
        fresh = false;
        return getToken({ skipCache: true });
      },
      controller.signal,
      (e) =>
        lock(
          e.status === 401
            ? "expired"
            : e.code === "ACCOUNT_SUSPENDED"
              ? "suspended"
              : "restricted",
        ),
    );
    let accountId = "";
    let checking = false;
    async function check() {
      if (
        !accountId ||
        checking ||
        controller.signal.aborted ||
        document.hidden
      )
        return;
      checking = true;
      try {
        const result = await api.checkAccount();
        if (controller.signal.aborted) return;
        if (result.id !== accountId) return lock("expired");
        setOffline(false);
      } catch (e) {
        if (!controller.signal.aborted) {
          if (e instanceof ApiError && e.status === 404) lock("expired");
          else setOffline(true);
        }
      } finally {
        checking = false;
      }
    }
    async function load() {
      setError(undefined);
      const { id } = await api.provision();
      let profile = null;
      try {
        profile = await api.read();
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 404)) throw e;
      }
      if (!controller.signal.aborted) {
        accountId = id;
        setState({ api, id, profile });
      }
    }
    load().catch(() => {
      if (!controller.signal.aborted) lock("unavailable");
    });
    const timer = setInterval(check, 60000);
    document.addEventListener("visibilitychange", check);
    window.addEventListener("online", check);
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", check);
      window.removeEventListener("online", check);
    };
  }, [getToken, attempt]);
  function saved(profile: Profile, message: string) {
    if (!state) return;
    setState({ ...state, profile });
    setEdit(false);
    setPictureOpen(false);
    setNotice(message);
  }
  const profile = state?.profile;
  return (
    <div className="member">
      {offline && (
        <p role="alert">
          Connection interrupted. Your last loaded data may be out of date.
          We’ll check access again when you reconnect.
        </p>
      )}
      {!state ? (
        <MemberRecovery failure={error} retry={() => retry((x) => x + 1)} />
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
              disabled={pictureOpen}
              onClick={() => {
                setNotice("");
                setEdit(true);
              }}
            >
              Edit profile
            </button>
          </div>
          <Preview draft={toDraft(profile)}>
            <PictureEditor
              key={profile.version}
              api={state.api}
              profile={profile}
              name={profile.display_name}
              onOpen={setPictureOpen}
              onSaved={saved}
              onConflict={(latest) =>
                saved(
                  latest,
                  "Profile refreshed. Review the latest picture before trying again.",
                )
              }
            />
          </Preview>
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
