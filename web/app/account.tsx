"use client";
import { useAuth, SignInButton } from "@clerk/nextjs";
import Member from "./profile/Member";
import Directory from "./admin/Directory";
export default function Account({ admin = false }: { admin?: boolean }) {
  return process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ? (
    <Session admin={admin} />
  ) : (
    <p>Configure Clerk to access this page.</p>
  );
}
function Session({ admin }: { admin: boolean }) {
  const { isLoaded, isSignedIn, userId, sessionId, getToken } = useAuth();
  if (!isLoaded) return <p>Checking session…</p>;
  if (!isSignedIn) return <SignInButton mode="modal" />;
  const key = userId + "-" + sessionId;
  return admin ? (
    <Directory key={key} getToken={getToken} />
  ) : (
    <Member key={key} getToken={getToken} />
  );
}
