---
name: ci-cd
description: CI/CD pipelines - Jenkins, GitHub Actions, build/test/deploy stages, artifacts, environments and release flow.
keywords: [ci, cd, pipeline, jenkins, jenkinsfile, actions, workflow, deploy, deployment, release, build, artifact]
allowed_tools: []
---

# CI/CD

- Read the pipeline definition (`Jenkinsfile`, `.github/workflows/*.yml`) and map stages: checkout, build, test, scan, package, deploy.
- Failing build: find the first real error in the log, not the last line; reproduce locally with the same command.
- Pipelines should be reproducible: pinned tool versions, cached dependencies, no secrets in logs (use credential stores).
- Deployments: promote the same artifact across environments; require approval for production; keep rollback steps documented.
