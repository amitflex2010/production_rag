"""Development only: uploads the sample policies through the API as each tenant's admin.

Safe to repeat: a title the tenant already has is skipped.
Usage: python -m app.upload_samples <samples folder>, with API_URL, AUTH_ISSUER and
SAMPLE_USER_PASSWORD set.
"""

import json
import os
import sys
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

# (method, path, token, body, content type) -> decoded JSON
Send = Callable[[str, str, str, bytes, str], Any]


def multipart(fields: list[tuple[str, str]], file_name: str, content: bytes) -> tuple[bytes, str]:
    """A form body. Only for our own sample names, which need no escaping."""
    boundary = uuid.uuid4().hex
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields
    ]
    head = (
        f"--{boundary}\r\nContent-Disposition: form-data; "
        f'name="file"; filename="{file_name}"\r\n\r\n'
    )
    parts.append(head.encode() + content + f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def upload_samples(folder: Path, token_for: Callable[[str], str], send: Send) -> int:
    """Returns how many documents were uploaded."""
    setup = json.loads((folder / "tenants.json").read_text(encoding="utf-8"))
    uploaded = 0
    for tenant in setup["tenants"]:
        admin = f"it.admin@{tenant['folder']}.example"
        token = token_for(admin)
        existing = send("GET", "/admin/documents", token, b"", "application/json")
        titles = {document["title"] for document in existing}
        for file in sorted((folder / tenant["folder"]).glob("*/*.txt")):
            content = file.read_bytes()
            title = content.decode().splitlines()[0].removeprefix("# ").strip()
            if title in titles:
                continue
            fields = [("title", title), ("departments", file.parent.name.upper())]
            body, content_type = multipart(fields, file.name, content)
            # A fresh token each time: they last only five minutes.
            send("POST", "/admin/documents", token_for(admin), body, content_type)
            uploaded += 1
    return uploaded


def password_token(issuer: str, username: str, password: str) -> str:
    """Development only: the sample sign-in client takes a password directly."""
    form = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": "helpdesk-dev-cli",
            "username": username,
            "password": password,
        }
    ).encode()
    url = f"{issuer}/protocol/openid-connect/token"
    with urllib.request.urlopen(url, form, timeout=10) as response:
        return str(json.load(response)["access_token"])


def main() -> None:
    api, issuer = os.environ["API_URL"], os.environ["AUTH_ISSUER"]
    password = os.environ["SAMPLE_USER_PASSWORD"]

    def token_for(username: str) -> str:
        return password_token(issuer, username, password)

    def send(method: str, path: str, token: str, body: bytes, content_type: str) -> Any:
        headers = {"Authorization": f"Bearer {token}", "Content-Type": content_type}
        request = urllib.request.Request(
            api + path, data=body or None, headers=headers, method=method
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    print(f"Uploaded {upload_samples(Path(sys.argv[1]), token_for, send)} documents.")


if __name__ == "__main__":
    main()
