---
name: debugging
description: Systematic debugging - reproduce, isolate, find the root cause, fix, and verify.
keywords: [debug, bug, bugs, error, exception, "stack trace", failing, crash, broken, fix, traceback]
allowed_tools: []
---

# Debugging

1. Reproduce or locate the failure (error text, stack trace, failing test). Read the code at the failing line first.
2. Form one hypothesis at a time and verify it with evidence (code, logs, a targeted test) rather than guessing.
3. Fix the root cause with the smallest change; do not refactor unrelated code.
4. Re-run the failing check and the nearby tests. Report what was run and the actual outcome.
5. If you cannot reproduce, say so and list what information is missing.
