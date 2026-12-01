---
name: observability-logs
description: Logs, metrics and tracing - Datadog, OpenSearch/Elasticsearch/Kibana, Grafana/Loki/Prometheus, CloudWatch; efficient investigation.
keywords: [logs, log, datadog, opensearch, elasticsearch, kibana, grafana, loki, prometheus, splunk, trace, tracing, metrics, observability, monitor, alert]
allowed_tools: []
---

# Logs and observability

- Scope every query: service + environment + tight time window; add a business/trace/correlation id when known.
- Start with an aggregated query (counts by status/error) before pulling raw log lines; keep result sizes small (token and credit cost).
- Correlate: deployment time vs first error, one failing trace end-to-end, then the downstream dependency.
- Summarise findings with timestamps, counts and evidence; redact personal data and secrets from anything you quote.
- If no log backend is connected, run `find_capabilities` (datadog, opensearch, elasticsearch, grafana) and enable one.
