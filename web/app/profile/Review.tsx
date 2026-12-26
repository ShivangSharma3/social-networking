import { useState } from "react";
import { editable, labels, toDraft, type Profile, type Draft } from "./api";

export default function Review({
  original,
  latest,
  draft,
  apply,
}: {
  original: Profile | null;
  latest: Profile;
  draft: Draft;
  apply: (next: Draft) => void;
}) {
  const before = toDraft(original),
    now = toDraft(latest);
  const [choices, choose] = useState<Partial<Record<keyof Draft, string>>>({});
  const different = editable.filter(
    (k) => now[k] !== before[k] && now[k] !== draft[k].trim(),
  );
  const conflicts = different.filter((k) => draft[k].trim() !== before[k]);
  function merge() {
    const next = { ...draft, username: latest.username };
    for (const k of different) next[k] = choices[k] ?? now[k];
    apply(next);
  }
  return (
    <div className="review">
      <h2>Review newer changes</h2>
      <p role="alert">
        Your profile changed elsewhere. Your draft is still here. Review the
        latest values before saving.
      </p>
      {different.map((k) => (
        <fieldset key={k}>
          <legend>{labels[k]}</legend>
          {conflicts.includes(k) ? (
            [
              ["Latest", now[k]],
              ["My draft", draft[k]],
            ].map(([title, value]) => (
              <label key={title}>
                <input
                  type="radio"
                  name={k}
                  checked={choices[k] === value}
                  onChange={() => choose({ ...choices, [k]: value })}
                />
                {title} — {value || "Empty"}
              </label>
            ))
          ) : (
            <p>Latest — {now[k] || "Empty"}</p>
          )}
        </fieldset>
      ))}
      <button
        disabled={conflicts.some((k) => choices[k] === undefined)}
        onClick={merge}
      >
        Continue editing
      </button>
    </div>
  );
}
