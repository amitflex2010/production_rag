"""Development only: embeds the sample texts and questions once and saves the vectors.

Usage: python -m app.record_vectors <samples folder> <output file>, with EMBEDDING_API_KEY set.
The sample data is invented; nothing else may be recorded.
"""

import json
import sys
from pathlib import Path

from app.repositories.embedder import OpenAIEmbedder
from app.services.chunking import chunk
from app.services.embeddings import batches, embedding_text
from app.services.parsing import parse
from app.services.recorded_vectors import digest, save
from app.settings import EmbeddingSettings


def sample_texts(folder: Path) -> list[str]:
    """What the pipeline would send for the sample policies, then every question."""
    texts = [
        embedding_text(passage.heading, passage.content)
        for file in sorted(folder.glob("*/*/*.txt"))
        for passage in chunk(parse("text/plain", file.read_bytes()))
    ]
    questions = json.loads((folder / "questions.json").read_text(encoding="utf-8"))
    return texts + [question["question"] for question in questions["questions"]]


def main() -> None:
    settings = EmbeddingSettings()
    embedder = OpenAIEmbedder(
        settings.api_key, model=settings.model, base_url=str(settings.base_url)
    )
    vectors: dict[str, list[float]] = {}
    for batch in batches(sample_texts(Path(sys.argv[1]))):
        vectors |= {digest(t): v for t, v in zip(batch, embedder.embed(batch), strict=True)}
    save(Path(sys.argv[2]), settings.model, vectors)
    print(f"Recorded {len(vectors)} vectors.")


if __name__ == "__main__":
    main()
