const characters =
  typeof Intl.Segmenter === "function"
    ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
    : null;

function initial(word: string) {
  // Uppercasing first keeps even an expanding letter such as ß to one initial.
  const text = word.normalize().toUpperCase();
  return (
    characters?.segment(text).containing(0)?.segment ?? Array.from(text)[0]
  );
}

export default function PicturePlaceholder({ name }: { name: string }) {
  const initials = (name.match(/\S+/gu) ?? [])
    .slice(0, 2)
    .map(initial)
    .join("");
  return (
    <div
      className="picture-placeholder"
      role="img"
      aria-label={
        initials
          ? `Profile picture placeholder, initials ${initials}`
          : "Profile picture placeholder"
      }
    >
      {initials || (
        <svg width="46" height="46" viewBox="0 0 48 48" aria-hidden="true">
          <circle cx="24" cy="15" r="9" fill="currentColor" />
          <path d="M7 42a17 15 0 0 1 34 0Z" fill="currentColor" />
        </svg>
      )}
    </div>
  );
}
