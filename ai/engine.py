from typing import Optional

from google import genai
from google.genai import types as genai_types
from openai import AsyncOpenAI

from ai.config import ai_config
from ai.exceptions import AIEngineError
from api.v1.utils.logger import get_logger

logger = get_logger("ai_engine")


class AIEngine:
    """Text generation backed by Gemini, falling back to OpenAI on any failure."""

    def __init__(self) -> None:
        self.__gemini: Optional[genai.Client] = None
        self.__openai: Optional[AsyncOpenAI] = None

    @property
    def _gemini(self) -> genai.Client:
        # Built lazily so a missing GEMINI_API_KEY only surfaces as a caught
        # failure on first use (triggering the OpenAI fallback), not an import-time crash.
        if self.__gemini is None:
            self.__gemini = genai.Client(api_key=ai_config.GEMINI_API_KEY or None)
        return self.__gemini

    @property
    def _openai(self) -> AsyncOpenAI:
        if self.__openai is None:
            self.__openai = AsyncOpenAI(api_key=ai_config.OPENAI_API_KEY or None)
        return self.__openai

    async def generate_text(
        self, prompt: str, *, system_instruction: Optional[str] = None
    ) -> str:
        try:
            return await self._generate_with_gemini(prompt, system_instruction)
        except Exception as exc:
            logger.warning(
                "Gemini generation failed, falling back to OpenAI",
                extra={"error_type": type(exc).__name__, "error_message": str(exc)},
            )

        try:
            return await self._generate_with_openai(prompt, system_instruction)
        except Exception as exc:
            logger.error(
                "OpenAI fallback also failed",
                extra={"error_type": type(exc).__name__, "error_message": str(exc)},
                exc_info=True,
            )
            raise AIEngineError(
                "Both Gemini and OpenAI failed to generate a response"
            ) from exc

    async def _generate_with_gemini(
        self, prompt: str, system_instruction: Optional[str]
    ) -> str:
        config = (
            genai_types.GenerateContentConfig(system_instruction=system_instruction)
            if system_instruction
            else None
        )
        response = await self._gemini.aio.models.generate_content(
            model=ai_config.GEMINI_MODEL,
            contents=prompt,
            config=config,
        )
        return response.text

    async def _generate_with_openai(
        self, prompt: str, system_instruction: Optional[str]
    ) -> str:
        messages = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        response = await self._openai.chat.completions.create(
            model=ai_config.OPENAI_MODEL,
            messages=messages,
        )
        return response.choices[0].message.content


ai_engine = AIEngine()
