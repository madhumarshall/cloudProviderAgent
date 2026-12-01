---
name: docker
description: Docker and Compose - writing/reviewing Dockerfiles, images, multi-stage builds, compose stacks, debugging containers.
keywords: [docker, dockerfile, container, containers, compose, image, docker-compose, registry, multistage]
allowed_tools: []
---

# Docker

- Review Dockerfiles for: pinned base image tags, multi-stage builds, non-root `USER`, `.dockerignore`, layer caching order (deps before source), minimal final image, `HEALTHCHECK`.
- Never bake secrets into images or compose files; use env vars, secrets, or build secrets.
- Compose: named volumes, networks, `depends_on` with healthchecks, env files kept out of git.
- Debug with `docker logs`, `docker inspect`, `docker exec` (ask before running commands that change state: build, run, stop, rm, prune).
