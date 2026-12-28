"""Development only: measures search on the sample questions with live vectors.

Usage: python -m app.search_eval <samples folder>, after the samples are uploaded and ready.
Exits with 1 if a target of story 3.1 or 3.2 is missed or anything hidden is returned.
"""

import json
import sys
from pathlib import Path

from app.repositories.database import get_engine
from app.repositories.embedder import OpenAIEmbedder
from app.services.search import SearchService
from app.services.search_eval import evaluate
from app.settings import EmbeddingSettings


def main() -> None:
    folder = Path(sys.argv[1])
    setup = json.loads((folder / "tenants.json").read_text(encoding="utf-8"))
    questions = json.loads((folder / "questions.json").read_text(encoding="utf-8"))["questions"]
    titles = {
        file.relative_to(folder).as_posix(): file.read_text(encoding="utf-8")
        .splitlines()[0]
        .removeprefix("# ")
        .strip()
        for file in folder.glob("*/*/*.txt")
    }
    settings = EmbeddingSettings()
    embedder = OpenAIEmbedder(
        settings.api_key, model=settings.model, base_url=str(settings.base_url)
    )
    report = evaluate(questions, setup, titles, SearchService(get_engine(), embedder).halves)
    print(report.summary())
    sys.exit(0 if report.passed() else 1)


if __name__ == "__main__":
    main()
