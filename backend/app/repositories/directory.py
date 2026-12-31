"""Users in Keycloak, through its admin API. Only the tenant setup command uses this."""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.services.tenant_setup import Account, DirectoryUnavailable, Person
from app.settings import KeycloakSettings

ATTEMPTS = 3


class KeycloakDirectory:
    def __init__(self, settings: KeycloakSettings) -> None:
        self._settings = settings
        self._base = str(settings.url).rstrip("/")
        self._admin = f"{self._base}/admin/realms/{settings.realm}"
        self._token: str | None = None

    def find(self, email: str) -> list[Account]:
        found: dict[str, dict[str, Any]] = {}
        for field in ("email", "username"):
            query = urllib.parse.urlencode({field: email, "exact": "true"})
            for user in self._call("GET", f"/users?{query}"):
                found[user["id"]] = user
        return [self._account(user) for user in found.values()]

    def create(self, person: Person, tenant_id: str) -> str:
        self._call(
            "POST",
            "/users",
            {
                "username": person.email,
                "email": person.email,
                # The operator vouches for the address; escalation email needs it.
                "emailVerified": True,
                "enabled": True,
                "firstName": person.first_name,
                "lastName": person.last_name,
                "attributes": {"tenant_id": [tenant_id], "departments": person.departments},
            },
        )
        (account,) = self.find(person.email)
        return account.id

    def add_roles(self, user_id: str, roles: list[str]) -> None:
        # Keycloak ignores roles sent with a new user, so they are mapped here.
        chosen = [self._call("GET", f"/roles/{role}") for role in roles]
        self._call("POST", f"/users/{user_id}/role-mappings/realm", chosen)

    def set_temporary_password(self, user_id: str, password: str) -> None:
        credential = {"type": "password", "value": password, "temporary": True}
        self._call("PUT", f"/users/{user_id}/reset-password", credential)

    def _account(self, user: dict[str, Any]) -> Account:
        attributes = user.get("attributes", {})
        path = f"/users/{user['id']}"
        return Account(
            id=user["id"],
            email=user.get("email") or user["username"],
            tenant_id=next(iter(attributes.get("tenant_id", [])), None),
            departments=attributes.get("departments", []),
            roles=[r["name"] for r in self._call("GET", f"{path}/role-mappings/realm")],
            has_password=any(
                c["type"] == "password" for c in self._call("GET", f"{path}/credentials")
            ),
        )

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        for fresh in (False, True):
            if fresh or self._token is None:
                self._token = self._sign_in()
            request = urllib.request.Request(
                self._admin + path,
                data=data,
                method=method,
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Content-Type": "application/json",
                },
            )
            try:
                # A repeated POST could act twice; running the command again is the way.
                return self._send(request, attempts=1 if method == "POST" else ATTEMPTS)
            except urllib.error.HTTPError as error:
                # The admin token lasts about a minute.
                if error.code != 401 or fresh:
                    raise DirectoryUnavailable(
                        f"Keycloak refused {method} {path.split('?')[0]} with {error.code}."
                    ) from error

    def _sign_in(self) -> str:
        form = urllib.parse.urlencode(
            {
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": self._settings.admin_username,
                "password": self._settings.admin_password.get_secret_value(),
            }
        ).encode()
        url = f"{self._base}/realms/master/protocol/openid-connect/token"
        try:
            reply = self._send(urllib.request.Request(url, data=form), attempts=ATTEMPTS)
        except urllib.error.HTTPError as error:
            raise DirectoryUnavailable(
                f"Keycloak refused the admin sign-in with {error.code}. Check "
                "KEYCLOAK_ADMIN_USERNAME and KEYCLOAK_ADMIN_PASSWORD."
            ) from error
        return str(reply["access_token"])

    def _send(self, request: urllib.request.Request, attempts: int) -> Any:
        for attempt in range(1, attempts + 1):
            try:
                with urllib.request.urlopen(
                    request, timeout=self._settings.timeout_seconds
                ) as response:
                    content = response.read()
                return json.loads(content) if content else None
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                if attempt == attempts:
                    raise DirectoryUnavailable("Keycloak cannot be reached.") from error
