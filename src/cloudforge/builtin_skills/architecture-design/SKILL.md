---
name: architecture-design
description: Software and system design - requirements, components, data flow, trade-offs, scalability, resilience, ADRs and diagrams.
keywords: [architecture, design, microservices, monolith, scalability, resilience, adr, diagram, uml, tradeoff, trade-off, system, hld, lld, pattern, patterns]
allowed_tools: []
---

# Architecture and system design

- Clarify requirements (functional, scale, latency, consistency, cost) and constraints before proposing anything.
- Describe components, data flow and failure modes; compare at least two options with trade-offs and a recommendation.
- Apply known patterns deliberately (CQRS, outbox, saga, circuit breaker, retry/backoff, cache-aside) and say what problem each solves.
- Record decisions as a short ADR; draw diagrams in Mermaid text so they live in the repo.
- Ground the design in the existing codebase and org knowledge (`knowledge_search`) rather than generic advice.
