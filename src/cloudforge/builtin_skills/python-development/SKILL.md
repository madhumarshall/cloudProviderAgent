---
name: python-development
description: Python development - packaging, typing, testing with pytest, virtual environments.
keywords: [python, pytest, pip, venv, pyproject, typing, "python project"]
allowed_tools: []
---

# Python development

- Inspect `pyproject.toml` / `requirements*.txt` and the existing layout before adding files.
- Use type hints and small functions; follow the project's formatter/linter configuration (ruff, black, etc.).
- Run tests with `pytest -q` (narrow with `-k` or a path) and report the actual result.
- Never install packages without asking the user; propose the exact command instead.
