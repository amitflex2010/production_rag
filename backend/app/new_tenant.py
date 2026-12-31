"""Creates a tenant and its users from a JSON file on standard input. Safe to repeat.

Usage: python -m app.new_tenant < tenant.json, with DB_USER set to the admin role and
KEYCLOAK_* set. Temporary passwords are printed once, to the screen only.
"""

import sys
from functools import partial

from pydantic import ValidationError
from sqlalchemy import create_engine

from app.repositories.database import database_url
from app.repositories.directory import KeycloakDirectory
from app.services.tenant_setup import (
    DirectoryUnavailable,
    SetupRefused,
    TenantFile,
    set_up_tenant,
)
from app.settings import KeycloakSettings


def main() -> None:
    try:
        # Windows editors may put a byte order mark first.
        spec = TenantFile.model_validate_json(sys.stdin.buffer.read().decode("utf-8-sig"))
    except ValidationError as error:
        problems = [
            f"  {'.'.join(str(part) for part in item['loc']) or 'file'}: {item['msg']}"
            for item in error.errors()
        ]
        sys.exit("The tenant file has mistakes:\n" + "\n".join(problems))
    directory = KeycloakDirectory(KeycloakSettings())
    engine = create_engine(database_url(), hide_parameters=True)
    try:
        set_up_tenant(spec, directory, engine, partial(print, flush=True))
    except SetupRefused as error:
        sys.exit(f"Refused, and nothing was changed: {error}")
    except DirectoryUnavailable as error:
        sys.exit(
            f"{error} Run the command again to finish; passwords shown above stay valid. If it "
            "then lists a user whose password you never saw, reset it in Keycloak."
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
