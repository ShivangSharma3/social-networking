"use client";
import { Show, SignInButton, SignUpButton } from "@clerk/nextjs";
export default function Home() {
  return (
    <section className="hero">
      <div>
        <small>01 / Your account</small>
        <h1>
          A space
          <br />
          of your own.
        </h1>
        <p>
          Start with a private account. Only you can open your member dashboard.
        </p>
        {process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ? (
          <>
            <Show when="signed-out">
              <SignUpButton mode="modal">
                <button>Create account ↗</button>
              </SignUpButton>{" "}
              <SignInButton mode="modal">
                <button className="light">Sign in</button>
              </SignInButton>
            </Show>
            <Show when="signed-in">
              <a className="button" href="/me">
                Open dashboard →
              </a>
            </Show>
          </>
        ) : (
          <aside>Local preview · Configure Clerk to enable sign-in.</aside>
        )}
      </div>
      <div className="art" aria-hidden="true">
        <i />
        <i />
        <i />
        <i />
        <b>✳</b>
      </div>
    </section>
  );
}
