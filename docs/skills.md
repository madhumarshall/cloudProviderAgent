# Skills

A skill is a directory containing `SKILL.md` (plus optional supporting files).

```
---
name: my-skill
description: One line on when to use it.
keywords: [foo, bar]
allowed_tools: [read_file]   # optional, advisory only
---
Instructions in Markdown...
```

Scopes and precedence (highest wins): project `./.cloudforge/skills/` > user `~/.cloudforge/skills/` > built-in.

Only metadata is scanned at task start; at most `max_selected_skills` relevant skills are loaded into context.
Skills cannot override policy or grant permissions. Use `cloudforge skills create|validate|enable|disable`.
A template is in `skills/_template/SKILL.md`. Drafted skills are saved only after you approve.
