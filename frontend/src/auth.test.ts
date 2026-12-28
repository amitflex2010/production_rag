import { expect, test } from "vitest";

import { oidcSettings } from "./auth";

test("sign-in uses the authorization code flow and comes back to this page", () => {
  const settings = oidcSettings("http://127.0.0.1:3000");

  expect(settings.client_id).toBe("helpdesk-web");
  expect(settings.response_type).toBe("code");
  expect(settings.redirect_uri).toBe("http://127.0.0.1:3000/");
  expect(settings.post_logout_redirect_uri).toBe("http://127.0.0.1:3000/");
  expect(settings.authority).toBe("http://127.0.0.1:8080/realms/helpdesk");
  expect(settings.disablePKCE).not.toBe(true);
});

test("tokens are kept in memory, not in the browser's storage", async () => {
  const settings = oidcSettings("http://127.0.0.1:3000");

  await settings.userStore?.set("user", "secret-token");

  expect(await settings.userStore?.get("user")).toBe("secret-token");
  expect(localStorage.length + sessionStorage.length).toBe(0);
});
