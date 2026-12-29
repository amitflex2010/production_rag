"""Development only: asks the 50 sample questions of the live models and scores the answers.

Usage: python -m app.answer_eval <samples folder>, after the samples are uploaded and ready.
Calls search and answering directly, so nothing is saved and no rate limit applies. Exits with 1
if the answers fall short and 2 if they could not be measured. Sends the questions and the found
passages to OpenAI.
"""

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from uuid import UUID

from sqlalchemy import Engine

from app.repositories import documents
from app.repositories.answerer import OpenAIAnswerer
from app.repositories.database import get_engine
from app.repositories.embedder import OpenAIEmbedder
from app.repositories.tenant import tenant_transaction
from app.services.answer_eval import evaluate
from app.services.questions import QuestionService
from app.services.search import SearchService
from app.settings import AnswerSettings, EmbeddingSettings


def not_ready(titles: Mapping[str, str], ready: Mapping[str, set[str]]) -> list[str]:
    """The sample files with no searchable document. Without them every question is refused,
    and the refusals would look perfect."""
    return sorted(path for path, title in titles.items() if title not in ready[path.split("/")[0]])


def _ready(engine: Engine, tenant_id: str) -> set[str]:
    with tenant_transaction(engine, UUID(tenant_id)) as connection:
        return documents.ready_titles(connection)


def main() -> int:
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
    engine = get_engine()
    missing = not_ready(titles, {t["folder"]: _ready(engine, t["id"]) for t in setup["tenants"]})
    if missing or not titles:
        print(f"Sample documents are not ready. Run make upload-samples first: {missing}")
        return 2
    embedding, answering = EmbeddingSettings(), AnswerSettings()
    search = SearchService(
        engine,
        OpenAIEmbedder(
            embedding.api_key,
            model=embedding.model,
            base_url=str(embedding.base_url),
            timeout_seconds=embedding.timeout_seconds,
            retries=embedding.retries,
        ),
    )
    model = OpenAIAnswerer(
        answering.api_key,
        model=answering.model,
        base_url=str(answering.base_url),
        reasoning_effort=answering.reasoning_effort,
        max_output_tokens=answering.max_output_tokens,
        timeout_seconds=answering.timeout_seconds,
        retries=answering.retries,
    )
    report = evaluate(questions, setup, titles, QuestionService(search, model).ask)
    print(report.summary())
    if report.errors:
        return 2
    return 0 if report.passed() else 1


if __name__ == "__main__":
    sys.exit(main())
