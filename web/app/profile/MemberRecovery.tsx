const states = {
  suspended: [
    "Account suspended",
    "Account access is restricted. Your profile is preserved. Check again after an administrator restores access.",
    "Check access again",
  ],
  restricted: [
    "Access unavailable",
    "Account access is restricted. Check again or sign out to switch accounts.",
    "Check access again",
  ],
  expired: [
    "Session expired",
    "Refresh your session to continue. If that fails, sign out and sign in again.",
    "Refresh session",
  ],
  unavailable: [
    "Profile temporarily unavailable",
    "We couldn’t load your account. Check your connection and try again.",
    "Retry",
  ],
} as const;
export type Failure = keyof typeof states;

export default function MemberRecovery({
  failure,
  retry,
}: {
  failure?: Failure;
  retry: () => void;
}) {
  if (!failure)
    return (
      <div className="load" role="status">
        Loading your profile…
      </div>
    );
  const [title, message, action] = states[failure];
  return (
    <div className="load recovery">
      <small>My account</small>
      <h1>{title}</h1>
      <p role="alert">{message}</p>
      <button onClick={retry}>{action}</button>
    </div>
  );
}
