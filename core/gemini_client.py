import asyncio
import json
import os
from typing import List, Optional, Tuple

import google.genai as genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, ValidationError

from core.config import GEMINI_API_KEY, EMBEDDING_MODEL, GEMINI_MODEL


class GeminiServiceError(RuntimeError):
    """Raised when Gemini API configuration, request, or response parsing fails."""


class GeminiService:
    """
    Wrapper around google.genai.Client() supporting structured generation
    and embeddings with explicit error handling.
    """

    def __init__(self, api_key: Optional[str] = None):
        """Initialize the Gemini client using provided key or GEMINI_API_KEY."""
        key = (api_key or GEMINI_API_KEY or os.getenv("GEMINI_API_KEY", "")).strip()
        if not key:
            self.client = None
        else:
            self.client = genai.Client(api_key=key)

    async def generate_structured(
        self,
        prompt: str,
        response_schema: type[BaseModel],
        image_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
        extra_images: Optional[List[Tuple[bytes, str]]] = None,
    ) -> BaseModel:
        """
        Generate structured output via Gemini.

        Args:
            prompt: The user prompt/text input
            response_schema: Pydantic model class for response format
            image_bytes: Optional primary image bytes for multimodal input
            mime_type: MIME type of the primary image
            extra_images: Optional list of (bytes, mime_type) tuples for multi-image comparison

        Returns:
            Instance of response_schema populated with model output
        """
        if not self.client:
            raise GeminiServiceError("Gemini API key is not configured.")

        parts: List[types.Part] = []

        if image_bytes and mime_type:
            parts.append(
                types.Part.from_bytes(
                    data=image_bytes,
                    mime_type=mime_type,
                )
            )

        if extra_images:
            for img_data, img_mime in extra_images:
                if img_data and img_mime:
                    parts.append(
                        types.Part.from_bytes(
                            data=img_data,
                            mime_type=img_mime,
                        )
                    )

        parts.append(types.Part(text=prompt))

        content = types.Content(
            role="user",
            parts=parts,
        )

        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=response_schema,
            temperature=0.2,
        )

        last_err = None
        response = None
        for attempt in range(3):
            try:
                response = await self.client.aio.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=content,
                    config=config,
                )
                break
            except genai_errors.APIError as e:
                last_err = e
                if getattr(e, "code", None) == 503 and attempt < 2:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                raise GeminiServiceError(f"Gemini generation failed ({e.code}): {e.message}") from e
            except Exception as e:
                raise GeminiServiceError(f"Gemini generation request error: {e}") from e

        if response is None and last_err is not None:
            raise GeminiServiceError(f"Gemini generation failed ({last_err.code}): {last_err.message}") from last_err

        raw_text = getattr(response, "text", None)
        if not raw_text:
            raise GeminiServiceError("Gemini returned an empty response.")

        try:
            data = json.loads(raw_text)
            return response_schema.model_validate(data)
        except (json.JSONDecodeError, ValidationError) as e:
            raise GeminiServiceError(f"Invalid structured output from Gemini: {e}") from e

    async def embed_text(self, text: str) -> List[float]:
        """
        Generate embedding vector via Gemini embedding model.

        Args:
            text: Text to embed

        Returns:
            List of float values representing the embedding vector
        """
        if not self.client:
            raise GeminiServiceError("Gemini API key is not configured.")

        try:
            response = await self.client.aio.models.embed_content(
                model=EMBEDDING_MODEL,
                contents=types.Content(
                    role="user",
                    parts=[types.Part(text=text)],
                ),
            )
        except genai_errors.APIError as e:
            raise GeminiServiceError(f"Gemini embedding failed ({e.code}): {e.message}") from e
        except Exception as e:
            raise GeminiServiceError(f"Gemini embedding request error: {e}") from e

        embeddings = getattr(response, "embeddings", None)
        if not embeddings or not getattr(embeddings[0], "values", None):
            raise GeminiServiceError("Gemini returned an empty embedding vector.")

        return list(embeddings[0].values)

    @staticmethod
    def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
        """
        Calculate cosine similarity between two vectors using numpy.
        Safely handles empty, zero, or mismatched-dimension vectors by returning 0.0.
        """
        import numpy as np

        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return 0.0

        arr_a = np.array(vec_a, dtype=np.float64)
        arr_b = np.array(vec_b, dtype=np.float64)

        norm_a = np.linalg.norm(arr_a)
        norm_b = np.linalg.norm(arr_b)

        if norm_a == 0 or norm_b == 0:
            return 0.0

        return float(np.dot(arr_a, arr_b) / (norm_a * norm_b))
