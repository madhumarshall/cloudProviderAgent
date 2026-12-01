---
name: git-workflow
description: Git workflow - inspecting history and changes, branches, and preparing commits safely.
keywords: [git, commit, branch, history, "git log", "git diff", changes, merge]
allowed_tools: []
---

# Git workflow

- CloudForge git tools are read-only (`git_status`, `git_diff`, `git_log`). State-changing git commands (commit, checkout, push) go through `run_command` and need explicit user approval.
- Never force-push, hard-reset, or clean; those are blocked by policy.
- Suggest conventional commit messages (`feat:`, `fix:`, `docs:`...) based on the actual diff. Do not commit unless the user asks.
