---
name: performance-tuning
description: Performance analysis - slow endpoints, queries, memory/CPU, JVM and Node tuning, caching, load testing.
keywords: [performance, slow, latency, throughput, memory, leak, cpu, profiling, profiler, cache, caching, optimize, optimization, bottleneck, jvm, gc]
allowed_tools: []
---

# Performance tuning

- Measure first: reproduce, capture a baseline (latency percentiles, CPU, heap, query time); never optimise by guess.
- Find the bottleneck: DB (`EXPLAIN`, N+1, missing indexes), I/O, serialization, locks, GC, external calls.
- Fix the biggest bottleneck only, then re-measure; keep before/after numbers in the report.
- Caching and async are last resorts: state the invalidation and failure behaviour.
