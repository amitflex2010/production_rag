"""Development only, run by "make test-restore": what a person relies on survives a restore.

"before" waits for the documents, asks a question as a sample user and prints the chat's id.
"after <id>", run against the restored app, checks that the sign-in, whose password the test changed
before the backup, finds the chat, that the other company cannot, and that a new upload is
processed.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

from app.upload_samples import multipart, password_token

OWNER = "hr.user@tenant-a.example"
ADMIN = "it.admin@tenant-a.example"
OUTSIDER = "hr.user@tenant-b.example"
OTHER_ADMIN = "it.admin@tenant-b.example"
QUESTION = "How many days of paid annual leave do full-time employees receive?"
# Processing the sample files, including the calls that embed them.
PROCESSING_SECONDS = 300


def sign_in(user: str, password: str) -> str:
    return password_token(os.environ["AUTH_ISSUER"], user, password)


def call(path: str, user: str, body: bytes | None = None, content_type: str = "") -> bytes:
    changed = user == OWNER and os.environ.get("PHASE") == "after"
    password = os.environ["CHANGED_PASSWORD" if changed else "SAMPLE_USER_PASSWORD"]
    headers = {"Authorization": f"Bearer {sign_in(user, password)}"}
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(os.environ["API_URL"] + path, data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return bytes(response.read())


def get(path: str, user: str) -> Any:
    return json.loads(call(path, user))


def expect(condition: bool, what: str) -> None:
    if not condition:
        sys.exit(f"FAILED: {what}")
    print(f"ok: {what}")


def wait_for_documents() -> None:
    """A document still being processed would change under the backup."""
    deadline = time.monotonic() + PROCESSING_SECONDS
    for admin in (ADMIN, OTHER_ADMIN):
        while True:
            statuses = {d["status"] for d in get("/admin/documents", admin)}
            if statuses == {"ready"} or time.monotonic() > deadline:
                break
            time.sleep(3)
        expect(statuses == {"ready"}, f"every document of {admin} is ready")


def before() -> None:
    wait_for_documents()
    reply = call(
        "/questions/stream", OWNER, json.dumps({"question": QUESTION}).encode(), "application/json"
    )
    events = [json.loads(line) for line in reply.splitlines()]
    expect(events[-1]["type"] == "done" and events[-1]["answered"], "the question was answered")
    print(next(e["id"] for e in events if e["type"] == "conversation"))


def after(chat: str) -> None:
    os.environ["PHASE"] = "after"
    try:
        sign_in(OWNER, os.environ["SAMPLE_USER_PASSWORD"])
        refused = False
    except urllib.error.HTTPError as error:
        refused = error.code in (400, 401) and b"invalid_grant" in error.read()
    expect(refused, "the password from before the change no longer works")
    saved = get(f"/conversations/{chat}", OWNER)
    expect(
        saved["turns"][0]["question"] == QUESTION,
        "the changed password signs in and finds the old chat",
    )
    try:
        call(f"/conversations/{chat}", OUTSIDER)
        status = 200
    except urllib.error.HTTPError as error:
        status = error.code
    expect(status == 404, "the other company cannot open it")

    body, content_type = multipart(
        [("title", "Added after the restore"), ("departments", "HR")],
        "after.txt",
        b"# Added after the restore\n\nThe library opens at nine.\n",
    )
    added = json.loads(call("/admin/documents", ADMIN, body, content_type))
    deadline = time.monotonic() + PROCESSING_SECONDS
    status_now = added["status"]
    while status_now in ("queued", "processing") and time.monotonic() < deadline:
        time.sleep(3)
        listed = get("/admin/documents", ADMIN)
        status_now = next(d["status"] for d in listed if d["id"] == added["id"])
    expect(status_now == "ready", "a new upload is saved and processed")


def main() -> None:
    if sys.argv[1] == "before":
        before()
    else:
        after(sys.argv[2])


if __name__ == "__main__":
    main()
