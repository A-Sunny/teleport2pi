---
name: python
description: Python-specific best practices, idioms, type hints, and common patterns.
tags:
  - python
  - programming
  - asyncio
  - typing
---

# Python Skill

## Purpose

Python-specific guidance for writing, reviewing, and improving Python code.

## Style Rules

- Follow PEP 8 (4-space indentation, snake_case names).
- Use type hints for all function signatures.
- Prefer explicit over implicit.
- Use f-strings for formatting (not `%` or `.format()`).
- Use `logging` not `print()` for diagnostic output in production code.

## Async Patterns (python-telegram-bot 21)

- Handler functions must be `async def`.
- Use `await` for all Telegram API calls.
- Use `asyncio.to_thread()` to run synchronous blocking code without blocking the event loop.
- Never use `time.sleep()` inside async code — use `asyncio.sleep()`.

## Common Idioms

```python
# Safe dict access
value = data.get("key", default)

# Type hints
def process(items: list[str]) -> dict[str, int]:
    ...

# Context manager for files
with open("file.txt", "r", encoding="utf-8") as f:
    content = f.read()

# asyncio.to_thread for sync operations in async context
result = await asyncio.to_thread(sync_function, arg1, arg2)
```

## Testing

- Prefer `unittest` with `unittest.mock` for mocking (stdlib, no extra deps).
- Use `AsyncMock` for async functions.
- Test edge cases: empty input, None, large values, encoding errors.

## Error Handling

- Catch specific exceptions, not bare `except:`.
- Always log exceptions with `logger.exception(...)` to capture the traceback.
- Return structured error dicts from tool handlers instead of raising.
