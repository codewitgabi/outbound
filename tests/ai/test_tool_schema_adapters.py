from ai.tools.schema import ToolSpec, to_gemini_tool, to_openai_tools


async def _noop_handler(db, trip_id, user_id, arguments):
    return {}


def _sample_spec() -> ToolSpec:
    return ToolSpec(
        name="sample_tool",
        description="A sample tool.",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=_noop_handler,
    )


def test_to_gemini_tool_shape():
    spec = _sample_spec()
    gemini_tool = to_gemini_tool([spec])
    assert len(gemini_tool.function_declarations) == 1

    decl = gemini_tool.function_declarations[0]
    assert decl.name == "sample_tool"
    assert decl.description == "A sample tool."
    assert decl.parameters_json_schema == spec.parameters


def test_to_openai_tools_shape():
    spec = _sample_spec()
    openai_tools = to_openai_tools([spec])
    assert openai_tools == [
        {
            "type": "function",
            "function": {
                "name": "sample_tool",
                "description": "A sample tool.",
                "parameters": spec.parameters,
            },
        }
    ]


def test_adapters_produce_consistent_parameters():
    spec = _sample_spec()
    gemini_tool = to_gemini_tool([spec])
    openai_tools = to_openai_tools([spec])
    assert (
        gemini_tool.function_declarations[0].parameters_json_schema
        == openai_tools[0]["function"]["parameters"]
    )
