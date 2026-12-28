import {
  InMemoryWebStorage,
  UserManager,
  WebStorageStateStore,
  type User,
  type UserManagerSettings,
} from "oidc-client-ts";

export interface Session {
  token: string;
  name: string;
}

export interface Auth {
  /** Finishes a sign-in if the identity provider has just sent the browser back. */
  start(): Promise<Session | null>;
  /** The current session, or null once it has ended. */
  session(): Promise<Session | null>;
  signIn(): Promise<void>;
  signOut(): Promise<void>;
}

export function oidcSettings(origin: string): UserManagerSettings {
  return {
    authority: import.meta.env.VITE_OIDC_AUTHORITY ?? "http://127.0.0.1:8080/realms/helpdesk",
    client_id: "helpdesk-web",
    response_type: "code",
    scope: "openid profile",
    redirect_uri: `${origin}/`,
    post_logout_redirect_uri: `${origin}/`,
    // Tokens stay in memory. Only the one-time values of a sign-in cross the redirect.
    userStore: new WebStorageStateStore({ store: new InMemoryWebStorage() }),
    stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
    automaticSilentRenew: true,
  };
}

function toSession(user: User | null): Session | null {
  if (!user || user.expired) return null;
  return { token: user.access_token, name: user.profile.preferred_username ?? "Signed in" };
}

export function oidcAuth(): Auth {
  const manager = new UserManager(oidcSettings(window.location.origin));
  let started: Promise<Session | null> | undefined;

  async function finishSignIn(): Promise<Session | null> {
    const query = new URLSearchParams(window.location.search);
    if (!query.has("state")) return toSession(await manager.getUser());
    try {
      return query.has("code") ? toSession(await manager.signinCallback() ?? null) : null;
    } finally {
      // The one-time code must not stay in the address bar or the history.
      window.history.replaceState(null, "", window.location.pathname);
    }
  }

  return {
    // Once only: React may ask twice, and a code can be used once.
    start: () => (started ??= finishSignIn()),
    session: async () => toSession(await manager.getUser()),
    signIn: () => manager.signinRedirect(),
    signOut: () => manager.signoutRedirect(),
  };
}
