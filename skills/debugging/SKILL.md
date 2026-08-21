---
name: debugging
description: Systematic debugging of Python code, tracebacks, and unexpected behavior.
tags:
  - debugging
  - errors
  - tracebacks
  - python
---

# Debugging Skill

## Purpose

Guide structured diagnosis and resolution of software bugs.

## Workflow

1. **Reproduce** — Understand the exact symptom (error message, unexpected output, wrong behavior).
2. **Locate** — Use `search_files` to find the relevant code. Read the full traceback carefully.
3. **Hypothesize** — Form a specific hypothesis about the cause before changing anything.
4. **Inspect** — Read the relevant files. Check imports, variable names, data types.
5. **Fix** — Make the smallest change that addresses the root cause.
6. **Verify** — Run a syntax check, then ask the user to test, or use `python_exec` to run a quick check.
7. **Report** — Explain what the bug was, what caused it, and what was changed.

## Rules

- Never guess and apply multiple changes at once. Fix one thing at a time.
- Read the traceback line-by-line. The error is usually at the last frame.
- Check for off-by-one errors, `None` values, wrong variable names.
- For Python: `AttributeError`, `KeyError`, `TypeError` usually indicate a data shape mismatch.
- Do not delete exception handling code — improve it instead.

## Common Debugging Commands

```
# Check syntax
run_command("python -m py_compile bot/commands.py")

# Run a quick test
python_exec("from bot import commands; print('import OK')")

# Find where an error originates
search_files("KeyError", path="bot/")
```
