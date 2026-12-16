import asyncio
import json

import function_app
from media_mcp import results, service


_TOOLS = {
    fn.get_trigger().get_dict_repr().get("toolName"): fn.get_user_function()
    for fn in function_app.app.get_functions()  # indexes once; calling get_functions twice raises duplicate-name errors
}


def _tool(name):
    return _TOOLS[name]


def test_tools_emit_structured_call_tool_results(monkeypatch):
    monkeypatch.setattr(service, "create_project", lambda title, brief="": results.ok("ok", {"project_id": "p-123"}))
    raw = asyncio.run(_tool("create_project")(context=json.dumps({"arguments": {"title": "t"}})))
    payload = json.loads(raw)
    assert payload["type"] == "call_tool_result"
    assert json.loads(payload["structuredContent"]) == {"project_id": "p-123"}


def test_tool_errors_become_mcp_error_results(monkeypatch):
    def boom(*_, **__):
        raise ValueError("bad size")

    monkeypatch.setattr(service, "generate_image", boom)
    raw = asyncio.run(_tool("generate_image")(context=json.dumps({"arguments": {"project_id": "p", "prompt": "x"}})))
    content = json.loads(json.loads(raw)["content"])
    assert content["isError"] is True and "bad size" in content["content"][0]["text"]


def test_get_guide_tool_returns_filled_workflow_and_catalog(monkeypatch):
    monkeypatch.setattr(service, "catalog", lambda: {"models": {"video": ["kling-v3-pro"]}})
    payload = json.loads(asyncio.run(_tool("get_guide")(context=json.dumps({"arguments": {}}))))
    text = json.loads(payload["content"])["content"][0]["text"]
    assert "{{" not in text and "visualize_storyboard" in text
    assert json.loads(payload["structuredContent"]) == {"models": {"video": ["kling-v3-pro"]}}
