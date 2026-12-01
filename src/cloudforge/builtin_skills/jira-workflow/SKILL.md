---
name: jira-workflow
description: Working from Jira tickets - read the issue, derive tasks and acceptance criteria, implement, and update the ticket.
keywords: [jira, ticket, story, epic, sprint, backlog, acceptance, criteria, issue-key, bug-report]
allowed_tools: []
---

# Jira-driven work

- Read the ticket (summary, description, acceptance criteria, comments, linked issues) via the `atlassian` MCP server (`/mcp add atlassian`; needs VPN for company instances).
- Restate the requirement and acceptance criteria, then find related Confluence pages and code before implementing.
- Implement in small steps with tests mapped to each acceptance criterion.
- Only add comments or transition tickets when the user asks; show the text first.
- Use the ticket key in branch/commit names, e.g. `feature/ABC-123-short-title`.
