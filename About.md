# About CloudForge

CloudForge is an **AI agent for AWS, Azure and Google Cloud on the command line**, built on the general-purpose ForgeAI core. You describe a goal in plain language ("audit IAM in my AWS account", "why is my AKS pod pending"). The model decides what to do next, CloudForge checks the action against a safety policy (with a cloud-aware read/change classifier), runs the tool if allowed, feeds the result back, and repeats until the goal is done. It also keeps the general file/code tools, sessions, memory, RAG, MCP and plugins.

```
Goal -> Model decision -> Policy check -> Tool run -> Observation -> Model decision -> ... -> Final answer
```

There is no fixed workflow. Tools, skills, MCP servers and plugins are *capabilities* the model picks from at run time.

> Status: unit-tested with mocks/fakes (offline). Live provider, cloud (AWS/Azure/GCP), vision, MCP-server, embedding and streaming paths have not been exercised against real services. See README "Cloud features".

---

## 1. What it can do (grouped)

| Group | Capabilities |
|---|---|
| **Talk to models** | OpenAI (Responses API), OpenAI-compatible endpoints, Ollama/local, Anthropic (own HTTP client, non-streaming). Per-run model override (`@model`, `$model`). |
| **Work on files and code** | list/read/search/write/edit/move/copy/delete, diff preview before changes, `undo` for file-tool changes, run shell commands/tests (with approval). |
| **Understand media/docs** | Images (png/jpg/gif/webp; vision models, OCR fallback; paste/screenshot), documents (pdf, docx, xlsx...). No audio/video. |
| **Private knowledge** | Local SQLite FTS5 knowledge base (optional embeddings), `knowledge_search/add`, `cloudforge knowledge add <folder>`, `/knowledge`, plus MCP servers for Jira, Confluence, AWS, Datadog, databases, etc. |
| **Extend** | Skills (Markdown playbooks, ~38 built in), MCP servers (own stdlib client), workspace plugins (subprocess-sandboxed Python tools), hooks (lifecycle scripts). |
| **Stay safe** | Policy engine (ask/plan/auto modes, workspace boundary, command filtering), secret redaction, key never stored in config/logs/sessions. |
| **Manage cost/context** | Output caps, old-tool-output shrinking, auto-drop of oldest turns, `/compact` (free) and `/compact ai` (paid), token budget, `/usage`, Anthropic prompt caching. |
| **Remember** | Sessions (multi-turn, resumable), long-term memory (`/memory`), project rules via `AGENTS.md` / `CLOUDFORGE.md`. |

---

## 2. Folder guide

### Entry points and installers (repo root)
| Path | Purpose |
|---|---|
| `pyproject.toml` | Package metadata, dependencies, `cloudforge` console script, pytest/ruff config. |
| `install.sh` / `install.cmd` | One-click installers (Ubuntu / Windows): find Python 3.11+, create `.venv`, install, test. |
| `scripts/` | Launchers (`cloudforge.sh`, `cloudforge.cmd`) and setup scripts used by the installers. |
| `README.md` | How to install and use. `About.md` (this file) is the conceptual overview. |
| `.gitignore`, `.gitattributes` | Keep secrets, venvs and runtime out of Git; enforce LF for shell scripts. |

### Source code: `src/cloudforge/`
| Folder / file | Role |
|---|---|
| `cli.py`, `cli_ui.py` | Typer command definitions and Rich terminal UI (progress, approvals, diffs, streaming). |
| `repl.py` | Interactive chat mode and its slash commands. |
| `setup_wizard.py` | First-run setup: provider, model, masked key entry, optional paid connection test. |
| `diagnostics.py` | `cloudforge doctor` checks (no secrets printed). |
| `runtime.py` | Wires settings, provider, tools, policy and session into a runnable agent. |
| `agent/` | The core loop, system prompt, project/memory context, history summarization, UI interface. |
| `providers/` | Model adapters behind one abstract interface (OpenAI, compatible, Anthropic, Ollama). |
| `tools/` | Tool registry plus built-in tools (filesystem, shell, web, documents, images, knowledge, memory, undo, plugins). |
| `policies/` | Permission engine deciding allow / ask / deny for every tool call. |
| `skills/` and `builtin_skills/` | Skill loader/selector and the shipped skill playbooks (`SKILL.md` each). |
| `hooks/` | Event hooks that run user scripts at lifecycle points. |
| `mcp/` | Minimal Model Context Protocol client and server catalog. |
| `sessions/` | Conversation storage and history compaction. |
| `config/` | Pydantic settings, credential lookup (env / keyring / .env), paths. |
| `logging/` | Logging setup with secret redaction. |
| `knowledge.py` | Private knowledge base (ingest, FTS5 search, optional embeddings). |
| `memory.py` | Long-term memory store. |
| `ollama_ctl.py` | Helper for local Ollama models. |

### Supporting folders
| Path | Purpose |
|---|---|
| `tests/` | pytest suite (fake providers, fake MCP server). No network or paid calls. |
| `skills/` | User/project skill template and custom skills (`_template/SKILL.md`). |
| `docs/` | Detailed guides: hooks, skills, troubleshooting. |
| `runtime/` | *Ignored by Git.* Optional legacy bundled Python; superseded by `.venv`. |
| `.venv/`, `.venv-linux/` | *Ignored.* Local virtual environments. |
| `~/.cloudforge/` (outside repo) | Per-user data: settings, sessions, memory, knowledge DB, undo snapshots, plugin state. Credentials are *not* here unless you choose a .env file. |

---

## 3. Technical details

**Language and stack**: Python 3.11+, `src/` layout.

| Concern | Choice |
|---|---|
| CLI | Typer |
| Terminal UI | Rich (tables, panels, Syntax diffs, live streaming) |
| Config/schemas | Pydantic v2 |
| Hosted model SDK | Official `openai` SDK, **Responses API** (OpenAI); Chat Completions for compatible endpoints |
| Anthropic | Custom stdlib HTTP client (no extra SDK), prompt-caching blocks |
| MCP | Own stdlib JSON-RPC client over stdio |
| Storage | JSON files, SQLite (FTS5) |
| Quality | pytest, ruff |

**Design patterns**
- **Agent loop (ReAct-style tool calling)** - iterative decide -> act -> observe with iteration/time/token limits and repeated-failure detection.
- **Adapter / Strategy** - `providers/base.py` defines `generate()`, `Capabilities`, and neutral messages; each provider converts to its own wire format.
- **Registry / manifest** - every tool declares name, schema, category, permission level, implementation, optional preview.
- **Policy engine (single enforcement point)** - all tool calls pass through one `evaluate()`; tools cannot bypass it.
- **Observer / hooks** - lifecycle events trigger user scripts.
- **Progressive disclosure** - skills show a short description first; full text loads only when selected (max 3).
- **Hybrid retrieval** - keyword FTS5 plus optional embeddings merged with reciprocal-rank fusion.
- **Sandboxed plugins** - plugin tools run in a subprocess.
- **Capability detection** - features (streaming, vision, tool calling) are checked per provider/model and degrade gracefully; no silent model switching.
- **Snapshot / memento** - undo stores pre-change file copies.

**Security principles**: keys are read from env/keyring/.env and never logged or put in prompts; outputs and memory are redacted; writes and commands require approval by default; paths are confined to the workspace.

---

## 4. Known limits
- Verified with mocks only; real-API behaviour may differ.
- Anthropic does not stream.
- Undo covers CloudForge file tools only, not shell commands or plugins.
- Vision-model detection is heuristic; audio/video are unsupported.
- MCP catalog package names are unverified.
- Switching workspace does not unload the old folder's plugins.
