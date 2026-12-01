---
name: sql-databases
description: SQL and relational databases - schema design, queries, indexes, migrations, performance, safe data changes.
keywords: [sql, query, queries, index, migration, flyway, liquibase, schema, postgres, mysql, join, transaction, mongodb, nosql, database]
allowed_tools: []
---

# SQL / databases

- Start read-only: inspect schema, constraints and existing indexes before proposing changes.
- Prefer explicit column lists, parameterised queries and bounded results (LIMIT); never concatenate user input into SQL.
- Performance: check execution plans (`EXPLAIN`), missing/unused indexes, N+1 patterns, SELECT *.
- Changes go through migrations (Flyway/Liquibase/Alembic) with a rollback plan; never run UPDATE/DELETE without a WHERE and a count check first.
- Use credentials only through configured environment variables / MCP servers; never print passwords or connection strings.
