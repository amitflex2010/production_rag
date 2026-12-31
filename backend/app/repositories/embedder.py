"""Turns text into vectors. The text is data: it is only ever sent to be embedded.

Errors carry messages of our own. OpenAI's can quote the text or part of the key.
"""

from collections.abc import Sequence
from typing import Protocol

import openai
from pydantic import SecretStr

from app.repositories import metering

# The size of the vector column.
DIMENSIONS = 1536


class EmbeddingUnavailable(Exception):
    """The service cannot be used right now; no fault of the file. The message is safe to show."""


class EmbeddingRejected(Exception):
    """The service refused this text. The message is safe to show."""


class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OpenAIEmbedder:
    def __init__(
        self,
        api_key: SecretStr | None,
        *,
        model: str,
        base_url: str,
        timeout_seconds: float = 30,
        retries: int = 2,
    ) -> None:
        self.model = model
        key = api_key.get_secret_value().strip() if api_key else ""
        # Without a key the worker still runs, and files wait.
        self._client = (
            openai.OpenAI(
                api_key=key, base_url=base_url, timeout=timeout_seconds, max_retries=retries
            )
            if key
            else None
        )

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self._client is None:
            raise EmbeddingUnavailable("Waiting for OpenAI: no API key is set")
        try:
            with metering.measured("embedding", self.model) as call:
                reply = self._client.embeddings.create(
                    model=self.model, input=list(texts), encoding_format="float"
                )
                call.took_tokens(reply.usage)
            data = sorted(reply.data, key=lambda item: item.index)
        except (openai.BadRequestError, openai.UnprocessableEntityError):
            raise EmbeddingRejected("OpenAI could not process the text") from None
        except (openai.AuthenticationError, openai.PermissionDeniedError):
            raise EmbeddingUnavailable("Waiting for OpenAI: the API key was rejected") from None
        except openai.RateLimitError:
            raise EmbeddingUnavailable("Waiting for OpenAI: rate limit or quota reached") from None
        except (openai.APIConnectionError, openai.InternalServerError):
            raise EmbeddingUnavailable("Waiting for OpenAI: it could not be reached") from None
        except openai.APIStatusError:
            raise EmbeddingUnavailable("Waiting for OpenAI: it refused the request") from None
        except Exception:  # an answer the client cannot read
            raise EmbeddingUnavailable("Waiting for OpenAI: unexpected answer") from None
        vectors = [item.embedding for item in data]
        if len(vectors) != len(texts) or any(len(v) != DIMENSIONS for v in vectors):
            raise EmbeddingUnavailable("Waiting for OpenAI: unexpected answer")
        return vectors
