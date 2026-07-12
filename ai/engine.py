import json
from typing import Optional

from google import genai
from google.genai import types as genai_types
from openai import AsyncOpenAI

from ai.config import ai_config
from ai.exceptions import AIEngineError
from ai.tools.schema import AgentTurnResult, ToolCall, ToolSpec, to_gemini_tool, to_openai_tools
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

    async def generate_with_tools(
        self,
        history: list[dict],
        tools: list[ToolSpec],
        *,
        system_instruction: Optional[str] = None,
    ) -> AgentTurnResult:
        """Tool-calling turn, Gemini-primary/OpenAI-fallback, same as generate_text.

        `history` is our own provider-agnostic canonical turn format (see
        ai/agent/orchestrator.py), rebuilt into each SDK's native shape fresh on
        every call — this is what makes the fallback safe mid tool-loop, since
        neither provider's native objects ever have to survive a provider switch.
        """
        try:
            return await self._gemini_with_tools(history, tools, system_instruction)
        except Exception as exc:
            logger.warning(
                "Gemini tool-calling turn failed, falling back to OpenAI",
                extra={"error_type": type(exc).__name__, "error_message": str(exc)},
            )

        try:
            return await self._openai_with_tools(history, tools, system_instruction)
        except Exception as exc:
            logger.error(
                "OpenAI tool-calling fallback also failed",
                extra={"error_type": type(exc).__name__, "error_message": str(exc)},
                exc_info=True,
            )
            raise AIEngineError(
                "Both Gemini and OpenAI failed to generate a response"
            ) from exc

    async def _gemini_with_tools(
        self,
        history: list[dict],
        tools: list[ToolSpec],
        system_instruction: Optional[str],
    ) -> AgentTurnResult:
        contents: list[genai_types.Content] = []
        for turn in history:
            role = turn["role"]
            if role == "user":
                contents.append(
                    genai_types.Content(
                        role="user", parts=[genai_types.Part(text=turn["content"])]
                    )
                )
            elif role == "assistant" and turn.get("tool_calls"):
                contents.append(
                    genai_types.Content(
                        role="model",
                        parts=[
                            genai_types.Part(
                                function_call=genai_types.FunctionCall(
                                    id=tc["id"], name=tc["name"], args=tc["arguments"]
                                )
                            )
                            for tc in turn["tool_calls"]
                        ],
                    )
                )
            elif role == "assistant":
                contents.append(
                    genai_types.Content(
                        role="model", parts=[genai_types.Part(text=turn["content"])]
                    )
                )
            elif role == "tool":
                contents.append(
                    genai_types.Content(
                        role="user",
                        parts=[
                            genai_types.Part.from_function_response(
                                name=turn["name"], response={"output": turn["content"]}
                            )
                        ],
                    )
                )

        config = genai_types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=[to_gemini_tool(tools)] if tools else None,
            automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(
                disable=True
            ),
        )
        response = await self._gemini.aio.models.generate_content(
            model=ai_config.GEMINI_MODEL, contents=contents, config=config
        )

        function_calls = response.function_calls or []
        tool_calls = [
            ToolCall(id=fc.id or f"call_{i}", name=fc.name, arguments=fc.args or {})
            for i, fc in enumerate(function_calls)
        ]
        text = response.text if not tool_calls else None

        usage: dict = {}
        if response.usage_metadata:
            usage = {
                "input_tokens": getattr(
                    response.usage_metadata, "prompt_token_count", None
                ),
                "output_tokens": getattr(
                    response.usage_metadata, "candidates_token_count", None
                ),
            }

        return AgentTurnResult(
            text=text, tool_calls=tool_calls, provider="gemini", usage=usage
        )

    async def _openai_with_tools(
        self,
        history: list[dict],
        tools: list[ToolSpec],
        system_instruction: Optional[str],
    ) -> AgentTurnResult:
        messages: list[dict] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})

        for turn in history:
            role = turn["role"]
            if role == "user":
                messages.append({"role": "user", "content": turn["content"]})
            elif role == "assistant" and turn.get("tool_calls"):
                messages.append(
                    {
                        "role": "assistant",
                        "content": turn.get("content"),
                        "tool_calls": [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(tc["arguments"]),
                                },
                            }
                            for tc in turn["tool_calls"]
                        ],
                    }
                )
            elif role == "assistant":
                messages.append({"role": "assistant", "content": turn["content"]})
            elif role == "tool":
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": turn["tool_call_id"],
                        "content": json.dumps(turn["content"]),
                    }
                )

        kwargs: dict = {"model": ai_config.OPENAI_MODEL, "messages": messages}
        if tools:
            kwargs["tools"] = to_openai_tools(tools)

        response = await self._openai.chat.completions.create(**kwargs)
        message = response.choices[0].message

        tool_calls = []
        for tc in message.tool_calls or []:
            if getattr(tc, "type", "function") != "function":
                continue
            try:
                arguments = json.loads(tc.function.arguments) if tc.function.arguments else {}
            except json.JSONDecodeError as exc:
                logger.warning(
                    "OpenAI returned malformed tool-call arguments",
                    extra={
                        "tool_name": tc.function.name,
                        "raw_arguments": tc.function.arguments,
                        "error_message": str(exc),
                    },
                )
                arguments = {"_raw": tc.function.arguments, "_error": "invalid_json"}
            tool_calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=arguments))

        text = message.content if not tool_calls else None

        usage: dict = {}
        if response.usage:
            usage = {
                "input_tokens": response.usage.prompt_tokens,
                "output_tokens": response.usage.completion_tokens,
            }

        return AgentTurnResult(
            text=text, tool_calls=tool_calls, provider="openai", usage=usage
        )


ai_engine = AIEngine()
