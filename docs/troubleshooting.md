# Troubleshooting

Start with `cloudforge doctor`.

| Symptom | Fix |
|---|---|
| "No provider configured" | run `cloudforge setup` |
| auth error | check `OPENAI_API_KEY` (env var overrides `.env`); rerun setup |
| model not found | `cloudforge models list --discover`, then `cloudforge models set <model>` |
| "Denied by policy" path error | the path is outside the workspace; use `-w` |
| command rejected | no shell: run a single program with plain args; see command policy in README |
| project hook not running | `cloudforge hooks validate`, then `cloudforge hooks trust` |
| run stops early | limit reached (iterations/timeout/budget) or approval denied; see final report stop reason |
| Windows `dir`/`type` fail | they are shell built-ins; use list_files/read_file tools |
| Logs | `~/.cloudforge/logs/` (redacted); add `-v` for verbose |
