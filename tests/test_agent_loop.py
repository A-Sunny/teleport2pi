"""
Tests for AgentLoop: normal response, tool call, tool error, iteration limit,
cancellation, fallback when tool calling not supported.
"""
import asyncio
import os
import sys
import unittest
from unittest.mock import MagicMock, AsyncMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bot"))

from tools.registry import Tool, ToolRegistry, PermissionLevel, ToolResult
from agent.confirmation import ConfirmationManager
from agent.loop import AgentLoop, LoopResult


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def _make_registry(tools: list[Tool] = None) -> ToolRegistry:
    registry = ToolRegistry()
    for t in (tools or []):
        registry.register(t)
    return registry


def _make_safe_tool(name: str, output: str = "tool output") -> Tool:
    def handler() -> dict:
        return {"success": True, "output": output}
    return Tool(
        name=name,
        description=f"Tool {name}",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=handler,
        permission=PermissionLevel.SAFE,
    )


def _make_ollama_normal(response: str = "Final answer"):
    """Mock OllamaClient that returns a normal response (no tool calls)."""
    mock = MagicMock()
    mock.chat_with_tools.return_value = (response, [])
    mock.chat.return_value = response
    return mock


def _make_ollama_with_tool_then_normal(tool_name: str, args: dict, final: str = "Done"):
    """Mock that returns one tool call then a normal response."""
    mock = MagicMock()
    call_count = [0]

    def side_effect(messages, model=None, tools=None):
        if call_count[0] == 0:
            call_count[0] += 1
            return "", [{"name": tool_name, "arguments": args}]
        return final, []

    mock.chat_with_tools.side_effect = side_effect
    return mock


class TestAgentLoopNormalResponse(unittest.TestCase):

    def _make_loop(self, ollama, registry=None):
        return AgentLoop(
            ollama=ollama,
            registry=registry or _make_registry(),
            confirmation_manager=ConfirmationManager(timeout=5),
            max_iterations=10,
        )

    def test_normal_response_no_tools(self):
        ollama = _make_ollama_normal("Hello!")
        loop = self._make_loop(ollama)
        result = _run(loop.run(
            messages=[{"role": "user", "content": "Hi"}],
            model="test-model",
            user_id=1,
        ))
        self.assertEqual(result.content, "Hello!")
        self.assertEqual(result.iterations, 0)
        self.assertFalse(result.cancelled)
        self.assertFalse(result.hit_iteration_limit)

    def test_single_tool_call(self):
        tool = _make_safe_tool("my_tool", output="tool result")
        registry = _make_registry([tool])
        ollama = _make_ollama_with_tool_then_normal("my_tool", {}, final="All done.")
        loop = self._make_loop(ollama, registry)
        result = _run(loop.run(
            messages=[{"role": "user", "content": "Do something"}],
            model="test-model",
            user_id=1,
        ))
        self.assertEqual(result.content, "All done.")
        self.assertEqual(result.iterations, 1)
        self.assertEqual(len(result.tool_calls_made), 1)
        self.assertEqual(result.tool_calls_made[0]["tool"], "my_tool")

    def test_iteration_limit(self):
        """Loop that always returns a tool call should hit the iteration limit."""
        mock = MagicMock()
        tool = _make_safe_tool("infinite_tool")
        registry = _make_registry([tool])

        def always_tool(messages, model=None, tools=None):
            return "", [{"name": "infinite_tool", "arguments": {}}]

        mock.chat_with_tools.side_effect = always_tool

        loop = AgentLoop(
            ollama=mock,
            registry=registry,
            confirmation_manager=ConfirmationManager(timeout=5),
            max_iterations=3,
        )
        result = _run(loop.run(
            messages=[{"role": "user", "content": "Go forever"}],
            model="test-model",
            user_id=1,
        ))
        self.assertTrue(result.hit_iteration_limit)
        self.assertEqual(result.iterations, 3)

    def test_cancellation(self):
        cancel_event = asyncio.Event()
        cancel_event.set()  # Already cancelled before start

        ollama = _make_ollama_normal("Should not reach")
        loop = self._make_loop(ollama)
        result = _run(loop.run(
            messages=[{"role": "user", "content": "Start"}],
            model="test-model",
            user_id=1,
            cancel_event=cancel_event,
        ))
        self.assertTrue(result.cancelled)

    def test_tool_error_handled(self):
        """Tool error is returned as a structured result, loop continues."""
        def failing_handler() -> dict:
            return {"success": False, "error": "file not found"}

        bad_tool = Tool(
            name="bad_tool",
            description="always fails",
            parameters={"type": "object", "properties": {}, "required": []},
            handler=failing_handler,
            permission=PermissionLevel.SAFE,
        )
        registry = _make_registry([bad_tool])

        call_count = [0]

        def one_tool_then_done(messages, model=None, tools=None):
            if call_count[0] == 0:
                call_count[0] += 1
                return "", [{"name": "bad_tool", "arguments": {}}]
            return "I see the tool failed, here is my answer.", []

        mock = MagicMock()
        mock.chat_with_tools.side_effect = one_tool_then_done

        loop = self._make_loop(mock, registry)
        result = _run(loop.run(
            messages=[{"role": "user", "content": "Try something"}],
            model="test-model",
            user_id=1,
        ))
        # The loop should complete normally; model's second response is used
        self.assertIn("answer", result.content)
        # Tool call recorded
        self.assertEqual(len(result.tool_calls_made), 1)
        self.assertFalse(result.tool_calls_made[0]["result"]["success"])

    def test_fallback_when_tool_calling_unsupported(self):
        """If chat_with_tools raises OllamaToolError, fall back to plain chat."""
        import agent.loop as _loop_mod

        # Capture the current module-level OllamaToolError (may be the fallback stub)
        _ToolError = _loop_mod.OllamaToolError

        mock = MagicMock()
        mock.chat_with_tools.side_effect = _ToolError("model doesn't support tools")
        mock.chat.return_value = "Plain response"

        loop = self._make_loop(mock)
        result = _run(loop.run(
            messages=[{"role": "user", "content": "Hi"}],
            model="no-tools-model",
            user_id=1,
        ))
        self.assertEqual(result.content, "Plain response")


    def test_status_callback_called(self):
        statuses = []

        async def cb(s: str) -> None:
            statuses.append(s)

        ollama = _make_ollama_normal("Done")
        loop = self._make_loop(ollama)
        _run(loop.run(
            messages=[{"role": "user", "content": "Hi"}],
            model="test-model",
            user_id=1,
            status_callback=cb,
        ))
        self.assertTrue(len(statuses) > 0)
        self.assertIn("🧠", statuses[0])


if __name__ == "__main__":
    unittest.main()
