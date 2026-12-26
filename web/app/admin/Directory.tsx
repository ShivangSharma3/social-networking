"use client";
import { useEffect, useState, useRef } from "react";
import { SignOutButton } from "@clerk/nextjs";
import {
  read,
  AccessError,
  type Page,
  type Stats,
  type MemberRow,
  type Token,
} from "./client";
import "./directory.css";

const initial = { q: "", profile: "", status: "", limit: "20", history: [""] };
const date = (value: string) =>
  new Date(value).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
const message = (e: unknown) =>
  e instanceof Error ? e.message : "Unable to load data.";

function Summary({ stats }: { stats: Stats }) {
  return (
    <div className="metrics" aria-label="All account totals">
      {(
        [
          ["Registered", stats.total],
          ["Active", stats.active],
          ["Profiles complete", stats.completed],
          ["Pending setup", stats.pending],
        ] as const
      ).map(([title, n]) => (
        <div key={title}>
          <span>{title}</span>
          <strong>{n.toLocaleString()}</strong>
        </div>
      ))}
    </div>
  );
}
function Detail({
  id,
  getToken,
  close,
  deny,
}: {
  id: string;
  getToken: Token;
  close: () => void;
  deny: (error: string) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [row, setRow] = useState<MemberRow>();
  const [error, setError] = useState("");
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    const control = new AbortController();
    read<MemberRow>(getToken, "/" + id, control.signal)
      .then((item) => {
        if (!control.signal.aborted) setRow(item);
      })
      .catch((e) => {
        if (control.signal.aborted) return;
        if (e instanceof AccessError) deny(message(e));
        else setError(message(e));
      });
    return () => {
      control.abort();
      dialog.close();
    };
  }, [id, getToken, deny]);
  return (
    <dialog ref={ref} onCancel={close} aria-label="Account details">
      <small>Account details</small>
      {row ? (
        <>
          <h2>{row.display_name || "Pending setup"}</h2>
          <dl>
            {[
              ["Account ID", row.id],
              ["Username", row.username ? "@" + row.username : "Unassigned"],
              ["Status", row.status],
              ["Profile", row.profile_completed ? "Complete" : "Pending"],
              ["Joined (UTC)", new Date(row.created_at).toUTCString()],
            ].map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
        </>
      ) : (
        <p role="status">{error || "Loading account…"}</p>
      )}
      <button onClick={close}>Close</button>
    </dialog>
  );
}
export default function Directory({ getToken }: { getToken: Token }) {
  const [filters, setFilters] = useState(initial);
  const [text, setText] = useState("");
  const [page, setPage] = useState<Page>();
  const [stats, setStats] = useState<Stats>();
  const [selected, select] = useState("");
  const [error, setError] = useState("");
  const [denied, deny] = useState("");
  const [refresh, reload] = useState(0);
  function reset() {
    setText("");
    setFilters(initial);
  }
  function change(key: "profile" | "status" | "limit", value: string) {
    setFilters((old) => ({ ...old, [key]: value, history: [""] }));
  }
  useEffect(() => {
    const timer = setTimeout(
      () =>
        setFilters((old) =>
          old.q === text.trim()
            ? old
            : { ...old, q: text.trim(), history: [""] },
        ),
      350,
    );
    return () => clearTimeout(timer);
  }, [text]);
  useEffect(() => {
    if (denied) return;
    const control = new AbortController();
    const { q, status, profile, history, limit } = filters;
    const query = new URLSearchParams({ limit });
    for (const [key, value] of Object.entries({
      q,
      status,
      profile,
      cursor: history.at(-1),
    }))
      if (value) query.set(key, value);
    setPage(undefined);
    setError("");
    read<Page>(getToken, "?" + query, control.signal)
      .then((value) => {
        if (!control.signal.aborted) setPage(value);
      })
      .catch((e) => {
        if (control.signal.aborted) return;
        if (e instanceof AccessError) deny(message(e));
        else setError(message(e));
      });
    return () => control.abort();
  }, [getToken, filters, refresh, denied]);
  const authorized = !!page;
  const needStats = !stats;
  useEffect(() => {
    if (!authorized || !needStats || denied) return;
    const control = new AbortController();
    read<Stats>(getToken, "/stats", control.signal)
      .then((value) => {
        if (!control.signal.aborted) setStats(value);
      })
      .catch((e) => {
        if (control.signal.aborted) return;
        if (e instanceof AccessError) deny(message(e));
        else setError("Totals unavailable. Refresh to retry.");
      });
    return () => control.abort();
  }, [getToken, authorized, needStats, denied, refresh]);
  function retry() {
    setPage(undefined);
    setStats(undefined);
    select("");
    deny("");
    setError("");
    reload((x) => x + 1);
  }
  useEffect(() => {
    if (denied) return;
    const timer = setInterval(retry, 5 * 60 * 1000);
    function refreshVisible() {
      if (document.visibilityState === "visible") retry();
    }
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [denied]);
  const loading = text.trim() !== filters.q || (!page && !error);
  const history = filters.history;
  return (
    <div className="directory">
      <div className="bar">
        <small>Administration</small>
        <nav>
          <a href="/me">My profile</a>
          <SignOutButton redirectUrl="/">
            <button className="quiet">Sign out ↗</button>
          </SignOutButton>
        </nav>
      </div>
      {denied ? (
        <div className="locked">
          <h1>Access unavailable</h1>
          <p role="alert">{denied}</p>
          <button onClick={retry}>Check access again</button>
        </div>
      ) : (
        <>
          <div className="bar">
            <h1>User directory</h1>
            <button className="secondary" onClick={retry}>
              ↻ Refresh
            </button>
          </div>
          {stats && <Summary stats={stats} />}
          <div className="tools">
            <input
              type="search"
              aria-label="Search users"
              placeholder="Search name or username"
              maxLength={80}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
            <select
              aria-label="Account status"
              value={filters.status}
              onChange={(e) => change("status", e.target.value)}
            >
              <option value="">All statuses</option>
              <option value="active">Active</option>
              <option value="suspended">Suspended</option>
            </select>
            <select
              aria-label="Profile completion"
              value={filters.profile}
              onChange={(e) => change("profile", e.target.value)}
            >
              <option value="">All profiles</option>
              <option value="complete">Complete</option>
              <option value="pending">Pending</option>
            </select>
            <button className="quiet" onClick={reset}>
              Clear
            </button>
          </div>
          {error && (
            <p role="alert">
              {error} <button onClick={retry}>Retry</button>
            </p>
          )}
          {loading ? (
            <p role="status">Loading directory…</p>
          ) : (
            page && (
              <>
                {page.items.length ? (
                  <table>
                    <thead>
                      <tr>
                        <th>Member</th>
                        <th>Profile</th>
                        <th>Status</th>
                        <th>Joined (UTC)</th>
                        <th>Account</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.map((row) => (
                        <tr key={row.id}>
                          <td>
                            <div className="person">
                              <span aria-hidden>
                                {row.display_name?.slice(0, 1).toUpperCase() ||
                                  "·"}
                              </span>
                              <div>
                                <strong>
                                  {row.display_name || "Unnamed member"}
                                </strong>
                                <div>
                                  {row.username
                                    ? "@" + row.username
                                    : "ID " + row.id.slice(0, 8)}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td data-field="Profile">
                            {row.profile_completed ? "Complete" : "Pending"}
                          </td>
                          <td data-field="Status">
                            <span
                              className={
                                row.status === "active" ? "active" : "paused"
                              }
                            >
                              {row.status}
                            </span>
                          </td>
                          <td data-field="Joined">{date(row.created_at)}</td>
                          <td>
                            <button
                              className="secondary"
                              aria-label={"View " + (row.username || row.id)}
                              onClick={() => select(row.id)}
                            >
                              View →
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p role="status">
                    No matching accounts. Try clearing the filters.
                  </p>
                )}
                <div className="bar pages">
                  <label>
                    Rows{" "}
                    <select
                      aria-label="Rows per page"
                      value={filters.limit}
                      onChange={(e) => change("limit", e.target.value)}
                    >
                      {[1, 10, 20, 50, 100].map((n) => (
                        <option key={n}>{n}</option>
                      ))}
                    </select>
                  </label>
                  <nav>
                    <button
                      className="quiet"
                      disabled={history.length === 1}
                      onClick={() =>
                        setFilters({
                          ...filters,
                          history: history.slice(0, -1),
                        })
                      }
                    >
                      ← Previous
                    </button>
                    <span>Page {history.length}</span>
                    <button
                      className="quiet"
                      disabled={!page.next_cursor}
                      onClick={() =>
                        setFilters({
                          ...filters,
                          history: [...history, page.next_cursor!],
                        })
                      }
                    >
                      Next →
                    </button>
                  </nav>
                </div>
              </>
            )
          )}
          {selected && (
            <Detail
              id={selected}
              getToken={getToken}
              close={() => select("")}
              deny={deny}
            />
          )}
          <div className="audit">
            Directory reads are logged. Totals cover all accounts.
          </div>
        </>
      )}
    </div>
  );
}
