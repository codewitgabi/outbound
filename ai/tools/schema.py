from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal

from google.genai import types as genai_types


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class AgentTurnResult:
    text: str | None
    tool_calls: list[ToolCall]
    provider: Literal["gemini", "openai"]
    usage: dict = field(default_factory=dict)


@dataclass
class ToolSpec:
    """One tool, described once, adaptable to either provider's SDK.

    `handler` is the deterministic function that actually executes when the
    model asks for this tool — the model only ever proposes a call; our code
    decides whether/how to run it (guard.txt: reasoning vs execution).
    """

    name: str
    description: str
    parameters: dict[str, Any]  # plain JSON-schema dict, shared by both providers
    handler: Callable[..., Awaitable[dict]]


def to_gemini_tool(specs: list[ToolSpec]) -> genai_types.Tool:
    return genai_types.Tool(
        function_declarations=[
            genai_types.FunctionDeclaration(
                name=spec.name,
                description=spec.description,
                parameters_json_schema=spec.parameters,
            )
            for spec in specs
        ]
    )


def to_openai_tools(specs: list[ToolSpec]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            },
        }
        for spec in specs
    ]
