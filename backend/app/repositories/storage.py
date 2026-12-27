"""Where uploaded files are kept. Keys are built from generated ids, never from file names."""

import shutil
from pathlib import Path
from typing import IO, Protocol


class FileStorage(Protocol):
    def save(self, key: str, content: IO[bytes]) -> None: ...

    def delete(self, key: str) -> None: ...

    def read(self, key: str) -> bytes: ...

    def size(self, key: str) -> int:
        """Raises FileNotFoundError when there is no such file."""
        ...


class LocalStorage:
    """Files in a local folder (a Compose volume)."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    @property
    def root(self) -> Path:
        return self._root

    def _path(self, key: str) -> Path:
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError("Storage key leaves the storage folder")
        return path

    def save(self, key: str, content: IO[bytes]) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        try:
            with partial.open("wb") as target:
                shutil.copyfileobj(content, target)
            partial.replace(path)  # never a half-written file under the real name
        finally:
            partial.unlink(missing_ok=True)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def size(self, key: str) -> int:
        return self._path(key).stat().st_size

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()
