"""What is sent to be embedded, and in what portions."""

from collections.abc import Iterator, Sequence

# Well inside OpenAI's limits of 2,048 inputs and 300,000 tokens a request: a token is at least
# one byte.
MAX_BATCH = 64
MAX_BATCH_BYTES = 250_000


def embedding_text(heading: str | None, content: str) -> str:
    return f"{heading}\n{content}" if heading else content


def batches(texts: Sequence[str]) -> Iterator[list[str]]:
    batch: list[str] = []
    size = 0
    for text in texts:
        length = len(text.encode())
        if batch and (len(batch) == MAX_BATCH or size + length > MAX_BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(text)
        size += length
    if batch:
        yield batch
