---
name: error-diagnosis
description: Diagnose and fix errors from pasted screenshots, stack traces or logs, then verify the fix.
keywords: [screenshot, stacktrace, traceback, exception, error, failed, failing, crash, fix this, image]
allowed_tools: []
---
# Error diagnosis and self-healing

1. **Read the evidence.** If an image is attached, transcribe the exact error text, codes, file names and line numbers first. Say what you could not read instead of guessing.
2. **Locate the cause.** Search the workspace (`search_files`, `read_file`) for the files, classes or config named in the error. Check versions, config and environment before changing code. Form one hypothesis at a time.
3. **Fix minimally.** Make the smallest change that addresses the root cause; do not mask errors (no blanket try/except, no disabling tests).
4. **Verify.** Re-run the failing command or tests with `run_command`. If it still fails, read the new error and repeat from step 2.
5. **Stop conditions.** Stop after about 3 different failed hypotheses, or when the fix needs credentials, infrastructure or a decision from the user; report what you tried and what you need.
6. **Report.** Root cause, files changed, command(s) run and their result, and anything unresolved.

Errors that come from outside the code (VPN/network, expired credentials, missing permissions, wrong environment variables) cannot be fixed by editing code: say so and tell the user exactly what to check.
