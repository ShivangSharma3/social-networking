import type { Draft } from "./api";
function Landscape() {
  return (
    <svg
      className="cover"
      viewBox="0 0 400 178"
      aria-hidden="true"
      preserveAspectRatio="xMidYMid slice"
    >
      <rect width="400" height="178" fill="#d3e7d9" />
      <circle cx="279" cy="69" r="40" fill="#fff3b8" />
      <path d="M0 80L73 43l72 48 40-25 54 39 84-57 77 47v90H0" fill="#99bdae" />
      <path d="M0 90Q64 50 139 101T270 94T400 68V180H0" fill="#588f79" />
      <path d="M0 110Q60 66 150 125T400 95V180H0" fill="#2c6558" />
      <path d="M0 114Q105 177 196 150T400 126V180H0" fill="#123f38" />
      {[10, 28, 43, 58, 72, 88, 114, 302, 322, 338, 355, 375, 393].map(
        (x, i) => (
          <path
            key={x}
            transform={`translate(${x} ${x < 100 ? 136 : 151}) scale(${0.45 + ((i * 7) % 11) / 15})`}
            d="M0-70l-10 28h5l-11 22h7L-22 3h44L9-20h7L5-42h5Z"
            fill="#123f38"
          />
        ),
      )}
      <path
        d="M142 48q7-2 11 4 2-8 11-9m9-12q5-1 8 3 2-5 7-6"
        fill="none"
        stroke="#265348"
        strokeWidth="2"
        strokeLinecap="round"
      />
    </svg>
  );
}
export default function Preview({
  draft,
  live = false,
}: {
  draft: Draft;
  live?: boolean;
}) {
  const initials = draft.display_name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => Array.from(word)[0])
    .join("")
    .toUpperCase();
  return (
    <div className="preview">
      <small>{live ? "Live preview" : "Profile card"}</small>
      <article>
        <Landscape />
        <div className="badge">{initials || "✳"}</div>
        <h2>{draft.display_name.trim() || "Your name"}</h2>
        <div className="user">@{draft.username.trim() || "username"}</div>
        <p>{draft.bio.trim() || (live ? "Your bio will appear here." : "")}</p>
        {(draft.location || draft.website) && (
          <div className="meta">
            {draft.location && <div>⌖ {draft.location}</div>}
            {draft.website && <div>↗ {draft.website}</div>}
          </div>
        )}
      </article>
      <div className="privacy">
        <svg
          width="16"
          height="16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          aria-hidden="true"
        >
          <rect x="3" y="7" width="10" height="8" rx="2" />
          <path d="M5 7V5a3 3 0 0 1 6 0v2" />
        </svg>
        Only you can see this profile.
      </div>
    </div>
  );
}
