"use client";
import { useAuth, SignInButton } from "@clerk/nextjs";
import Member from "./profile/Member";
export default function Account() {
  return process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ? (
    <Session />
  ) : (
    <p>Configure Clerk to access this page.</p>
  );
}
function Session() {
  const { isLoaded, isSignedIn, userId, sessionId, getToken } = useAuth();
  if (!isLoaded) return <p>Checking session…</p>;
  if (!isSignedIn) return <SignInButton mode="modal" />;
  const key = userId + "-" + sessionId;
  return <Member key={key} getToken={getToken} />;
}
