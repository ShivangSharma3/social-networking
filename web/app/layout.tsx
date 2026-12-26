import { ClerkProvider } from "@clerk/nextjs";
import "./style.css";
export const metadata = { title: "Social Networking · Member space" };
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header>
          <a href="/">✳ Social Networking</a>
          <small>Member space</small>
        </header>
        <main>
          {process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ? (
            <ClerkProvider
              signInFallbackRedirectUrl="/me"
              signUpFallbackRedirectUrl="/me"
            >
              {children}
            </ClerkProvider>
          ) : (
            children
          )}
        </main>
      </body>
    </html>
  );
}
