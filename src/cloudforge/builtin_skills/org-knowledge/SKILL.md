---
name: org-knowledge
description: Learn organisation knowledge (Confluence, Jira, wikis, Azure/AWS docs, runbooks) into the local knowledge base and use it when coding, debugging and reviewing.
keywords: [confluence, wiki, runbook, runbooks, knowledge, learn, onboarding, standards, guidelines, internal, conventions, playbook, remember]
allowed_tools: []
---

# Organisation knowledge

- Before guessing at company conventions, architecture or runbooks, call `knowledge_search`.
- To learn: fetch pages with the enabled MCP server (e.g. Confluence/Jira via `atlassian`, cloud docs via `aws`/`azure`), keep only what is stable and useful, then store it with `knowledge_add` (text + title). Add a source URL/page id in the title.
- Never store secrets, tokens, personal data or raw logs. Summarise instead of copying large volumes.
- For semantic search offer `enable_vector_search` (it may cost money; ask first). Without it, keyword search still works.
- When retrieved knowledge conflicts with the code, say so and trust the code.
- Not available? `find_capabilities` for the right MCP server, then `enable_capability`.
