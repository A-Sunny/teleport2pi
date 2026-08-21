---
name: coding
description: General software development, code reading, editing, debugging, and testing.
tags:
  - programming
  - software
  - development
  - code
---

# Coding Skill

## Purpose

Guide the model through software development tasks: reading code, making targeted changes, testing, and reporting results honestly.

## Workflow

1. **Read before writing** — Always read the relevant file(s) before proposing changes.
2. **Smallest change principle** — Make the minimal modification that solves the problem. Preserve existing style, comments, and unrelated code.
3. **Verify** — After editing, re-read the modified file (or run a syntax check) to confirm the change is correct.
4. **Report honestly** — Describe exactly what was changed. Do not claim to have fixed something unless a verification step confirmed it.

## Rules

- Use `read_file` before `edit_file` or `write_file`.
- Prefer `edit_file` over `write_file` for existing files.
- After editing, use `run_command` with `python -m py_compile <file>` to check for syntax errors in Python files.
- Never delete unrelated code.
- If unsure about the impact of a change, describe it and ask the user to confirm.

## Common Patterns

### Reading code
```
read_file("bot/bot.py")
```

### Targeted edit
```
edit_file("bot/bot.py", old_content="...", new_content="...")
```

### Syntax check
```
run_command("python -m py_compile bot/bot.py")
```

### Finding something
```
search_files("RATE_LIMIT", path="bot/", file_pattern="*.py")
```
