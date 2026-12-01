---
name: pull-request-analysis
description: Analyse pull requests and diffs - scope, risk, correctness, tests, security, and a structured review.
keywords: [pr, pull, request, merge, diff, review, reviewer, patch, changeset, gitlab, bitbucket]
allowed_tools: []
---

# Pull request analysis

- Get the diff (`git_diff`, or the GitHub/Git MCP server) and the PR description/ticket; summarise intent in two lines.
- Check: correctness and edge cases, error handling, backward compatibility (APIs, DB migrations, config), tests added/updated, performance, security (input validation, authz, secrets).
- Classify findings: blocker / should-fix / nit. Cite file and line. Suggest a concrete fix.
- Look for missing pieces: migration scripts, docs, feature flags, rollback path.
- Do not approve or merge; do not push. Report your verdict and the evidence.
