"""
Tests for ToolRegistry: registration, discovery, argument validation, unknown tools.
"""
import sys
import os
import asyncio
import unittest

# Set up sys.path so bot/ modules are importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bot"))

from tools.registry import Tool, ToolRegistry, PermissionLevel, ToolResult


def _make_tool(name="test_tool", permission=PermissionLevel.SAFE, enabled=True):
    def handler(value: str = "ok") -> dict:
        return {"success": True, "output": f"got {value}"}
    return Tool(
        name=name,
        description="A test tool",
        parameters={"type": "object", "properties": {"value": {"type": "string"}}, "required": []},
        handler=handler,
        permission=permission,
        enabled=enabled,
    )


class TestToolRegistryRegistration(unittest.TestCase):

    def test_register_and_get(self):
        registry = ToolRegistry()
        tool = _make_tool("alpha")
        registry.register(tool)
        self.assertIs(registry.get("alpha"), tool)

    def test_duplicate_raises(self):
        registry = ToolRegistry()
        registry.register(_make_tool("dup"))
        with self.assertRaises(ValueError):
            registry.register(_make_tool("dup"))

    def test_get_missing_returns_none(self):
        registry = ToolRegistry()
        self.assertIsNone(registry.get("nonexistent"))

    def test_list_enabled_excludes_disabled(self):
        registry = ToolRegistry()
        registry.register(_make_tool("active", enabled=True))
        registry.register(_make_tool("off", permission=PermissionLevel.DISABLED))
        enabled = registry.list_enabled()
        names = [t.name for t in enabled]
        self.assertIn("active", names)
        self.assertNotIn("off", names)

    def test_list_by_category(self):
        registry = ToolRegistry()
        t = _make_tool("cat_tool")
        t.category = "Files"
        registry.register(t)
        by_cat = registry.list_by_category()
        self.assertIn("Files", by_cat)

    def test_unregister(self):
        registry = ToolRegistry()
        registry.register(_make_tool("removeme"))
        registry.unregister("removeme")
        self.assertIsNone(registry.get("removeme"))


class TestOllamaSchema(unittest.TestCase):

    def test_schema_format(self):
        registry = ToolRegistry()
        registry.register(_make_tool("my_tool"))
        schema = registry.to_ollama_schema()
        self.assertEqual(len(schema), 1)
        entry = schema[0]
        self.assertEqual(entry["type"], "function")
        self.assertIn("function", entry)
        fn = entry["function"]
        self.assertEqual(fn["name"], "my_tool")
        self.assertIn("description", fn)
        self.assertIn("parameters", fn)

    def test_disabled_tool_not_in_schema(self):
        registry = ToolRegistry()
        registry.register(_make_tool("visible"))
        registry.register(_make_tool("hidden", permission=PermissionLevel.DISABLED))
        schema = registry.to_ollama_schema()
        names = [e["function"]["name"] for e in schema]
        self.assertIn("visible", names)
        self.assertNotIn("hidden", names)


class TestToolExecution(unittest.TestCase):

    def _run(self, coro):
        return asyncio.get_event_loop().run_until_complete(coro)

    def test_execute_safe_tool(self):
        registry = ToolRegistry()
        registry.register(_make_tool("exec_me"))
        result = self._run(registry.execute("exec_me", {"value": "hello"}))
        self.assertTrue(result.success)
        self.assertIn("hello", result.output)

    def test_execute_unknown_tool(self):
        registry = ToolRegistry()
        result = self._run(registry.execute("ghost", {}))
        self.assertFalse(result.success)
        self.assertIn("Unknown tool", result.error)

    def test_execute_disabled_tool(self):
        registry = ToolRegistry()
        registry.register(_make_tool("off_tool", permission=PermissionLevel.DISABLED))
        result = self._run(registry.execute("off_tool", {}))
        self.assertFalse(result.success)
        self.assertIn("disabled", result.error.lower())

    def test_execute_timeout(self):
        import time

        def slow_handler() -> dict:
            time.sleep(5)
            return {"success": True, "output": "done"}

        tool = Tool(
            name="slow",
            description="slow",
            parameters={"type": "object", "properties": {}, "required": []},
            handler=slow_handler,
            timeout=1,
        )
        registry = ToolRegistry()
        registry.register(tool)
        result = self._run(registry.execute("slow", {}))
        self.assertFalse(result.success)
        self.assertIn("timed out", result.error.lower())

    def test_tool_result_to_dict_success(self):
        r = ToolResult(tool_name="x", success=True, output="hello")
        d = r.to_dict()
        self.assertTrue(d["success"])
        self.assertEqual(d["output"], "hello")

    def test_tool_result_to_dict_failure(self):
        r = ToolResult(tool_name="x", success=False, error="bad thing")
        d = r.to_dict()
        self.assertFalse(d["success"])
        self.assertEqual(d["error"], "bad thing")


if __name__ == "__main__":
    unittest.main()
