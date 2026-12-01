# Hooks

Events: before_agent_start, after_agent_start, before_model_call, after_model_call, before_tool_call, after_tool_call,
before_file_write, after_file_write, before_command, after_command, on_error, on_agent_stop.

Configure in `~/.cloudforge/hooks.json` (user) or `./.cloudforge/hooks.json` (project):

```json
[{"name": "lint", "event": "after_file_write", "command": ["ruff", "check", "."]}]
```

- Command hooks receive a redacted JSON payload on stdin; a non-zero exit on a `before_*` event blocks the action.
- Hook commands are screened by the same command policy and run with a timeout.
- Project hooks do not run until trusted: `cloudforge hooks trust`. Editing the file revokes trust.
- Invalid hooks never run. Use `cloudforge hooks list|inspect|enable|disable|validate`.
