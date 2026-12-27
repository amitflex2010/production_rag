"""Reads an upload form without trusting the size the client declares.

The endpoint takes the raw request, so sign-in and role checks run before any of the body is read.
"""

import unicodedata
from typing import Annotated, Any

from fastapi import HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.datastructures import FormData, UploadFile
from starlette.types import Message

MAX_FILE_BYTES = 20 * 1024 * 1024
# Room for the part headers and the other fields.
MAX_BODY_BYTES = MAX_FILE_BYTES + 64 * 1024

# PostgreSQL text cannot hold NUL, and no name needs other control characters.
NO_CONTROLS = r"^[^\x00-\x1f\x7f]*$"
DepartmentCode = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=NO_CONTROLS)]
Title = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=NO_CONTROLS),
]


class UploadFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    departments: list[DepartmentCode] = Field(default=[], max_length=50)


# For the API description only; the body is read by read_upload.
OPENAPI_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "title": {"type": "string"},
                        "departments": {"type": "array", "items": {"type": "string"}},
                    },
                }
            }
        },
    }
}


# A new version: the title and departments stay as they are.
VERSION_OPENAPI_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


def too_large() -> HTTPException:
    return HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Files are limited to 20 MB")


def _invalid(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


def safe_name(name: str) -> str:
    """The last part of the name, without control characters. Stored as a label only."""
    last = name.replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(c for c in last if not unicodedata.category(c).startswith("C"))[-255:]


async def read_form(request: Request) -> FormData:
    received = 0

    async def counted() -> Message:
        nonlocal received
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > MAX_BODY_BYTES:
            raise too_large()
        return message

    return await Request(request.scope, counted).form(max_files=1, max_fields=60)


def parse_file(form: FormData) -> UploadFile:
    file = form.get("file")
    if not isinstance(file, UploadFile):
        raise _invalid("A file is required")
    if (file.size or 0) > MAX_FILE_BYTES:
        raise too_large()
    return file


def parse_file_only(form: FormData) -> UploadFile:
    if any(key != "file" for key in form):
        raise _invalid("A new version takes a file only")
    return parse_file(form)


def parse_form(form: FormData) -> tuple[UploadFile, UploadFields]:
    file = parse_file(form)
    values: dict[str, Any] = {key: form.get(key) for key in form if key != "file"}
    if "departments" in values:
        values["departments"] = form.getlist("departments")
    try:
        return file, UploadFields.model_validate(values)
    except ValidationError:
        raise _invalid("Invalid title or departments") from None
