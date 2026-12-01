"""Curated MCP server catalog + local intent matching.

This is a *starting-point list*, not a guarantee: package names, environment variables and flags come from the
servers' public documentation and can change. Nothing here is installed or started without user approval, and
``cloudforge mcp search`` queries the official MCP registry for anything not listed. Every entry can be edited in
``~/.cloudforge/mcp.json``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class EnvField:
    """A value the server needs, supplied through an environment variable (never stored in project files)."""

    name: str
    label: str
    secret: bool = False
    required: bool = True
    default: str = ""


@dataclass(frozen=True)
class CatalogEntry:
    id: str
    name: str
    description: str
    group: str  # database | spreadsheet | web | code | memory
    keywords: tuple[str, ...]
    runner: str  # npx | uvx
    package: str
    args: tuple[str, ...] = ()  # ${VAR} is expanded from the environment at launch
    fields: tuple[EnvField, ...] = ()
    fixed_env: dict[str, str] = field(default_factory=dict)
    notes: str = ""


CATALOG: dict[str, CatalogEntry] = {e.id: e for e in [
    CatalogEntry("mongodb", "MongoDB", "Query and inspect MongoDB / Atlas (official server).", "database",
                 ("mongo", "mongodb", "atlas", "collection", "collections"), "npx", "mongodb-mcp-server",
                 fields=(EnvField("MDB_MCP_CONNECTION_STRING", "MongoDB connection string (mongodb://user:pass@host:27017/db or mongodb+srv://...)", True),),
                 fixed_env={"MDB_MCP_READ_ONLY": "true"}, notes="Started read-only (MDB_MCP_READ_ONLY=true). Needs Node.js (npx)."),
    CatalogEntry("mysql", "MySQL / MariaDB", "Run read-only SQL against MySQL or MariaDB.", "database",
                 ("mysql", "mariadb"), "npx", "@benborla29/mcp-server-mysql",
                 fields=(EnvField("MYSQL_HOST", "MySQL host", default="127.0.0.1"), EnvField("MYSQL_PORT", "MySQL port", default="3306"),
                         EnvField("MYSQL_USER", "MySQL username"), EnvField("MYSQL_PASS", "MySQL password", True),
                         EnvField("MYSQL_DB", "MySQL database name", required=False)),
                 notes="Write operations are disabled by the server unless explicitly enabled. Needs Node.js."),
    CatalogEntry("postgres", "PostgreSQL", "Read-only SQL queries and schema inspection for PostgreSQL.", "database",
                 ("postgres", "postgresql", "psql", "pg"), "npx", "@modelcontextprotocol/server-postgres", args=("${POSTGRES_URL}",),
                 fields=(EnvField("POSTGRES_URL", "PostgreSQL URL (postgresql://user:password@host:5432/dbname)", True),),
                 notes="Read-only by design. Needs Node.js."),
    CatalogEntry("sqlite", "SQLite", "Query a local SQLite database file.", "database", ("sqlite", "sqlite3"), "uvx", "mcp-server-sqlite",
                 args=("--db-path", "${SQLITE_DB_PATH}"), fields=(EnvField("SQLITE_DB_PATH", "Path to the .db / .sqlite file"),),
                 notes="Needs 'uv' (uvx) installed: pip install uv."),
    CatalogEntry("sqlserver", "Microsoft SQL Server", "Query SQL Server / Azure SQL.", "database",
                 ("sqlserver", "mssql", "tsql"), "uvx", "microsoft_sql_server_mcp",
                 fields=(EnvField("MSSQL_SERVER", "SQL Server host"), EnvField("MSSQL_DATABASE", "SQL Server database name"),
                         EnvField("MSSQL_USER", "SQL Server username"), EnvField("MSSQL_PASSWORD", "SQL Server password", True)),
                 notes="Needs 'uv' (uvx) and an ODBC driver. Catalog entry unverified - adjust via 'cloudforge mcp add' if it differs."),
    CatalogEntry("redis", "Redis", "Inspect and query Redis keys.", "database", ("redis",), "npx", "@modelcontextprotocol/server-redis",
                 args=("${REDIS_URL}",), fields=(EnvField("REDIS_URL", "Redis URL (redis://:password@host:6379)", True),), notes="Needs Node.js."),
    CatalogEntry("excel", "Excel", "Read and analyze .xlsx workbooks (sheets, ranges, formulas).", "spreadsheet",
                 ("excel", "xlsx", "xlsm", "spreadsheet", "workbook", "worksheet"), "npx", "@negokaz/excel-mcp-server",
                 fixed_env={"EXCEL_MCP_PAGING_CELLS_LIMIT": "4000"}, notes="Needs Node.js. No credentials needed."),
    CatalogEntry("github", "GitHub", "Search repos, issues and pull requests on GitHub.", "code", ("github",),
                 "npx", "@modelcontextprotocol/server-github",
                 fields=(EnvField("GITHUB_PERSONAL_ACCESS_TOKEN", "GitHub personal access token", True),), notes="Needs Node.js. Use a least-privilege token."),
    CatalogEntry("fetch", "Web fetch", "Fetch a web page and convert it to markdown.", "web", ("webpage", "website", "scrape"),
                 "uvx", "mcp-server-fetch", notes="Needs 'uv' (uvx). Reaches the internet."),
    CatalogEntry("playwright", "Browser (Playwright)", "Drive a real browser: navigate, click, screenshot.", "web",
                 ("browser", "playwright", "selenium"), "npx", "@playwright/mcp@latest", notes="Needs Node.js. Downloads a browser on first use."),
    CatalogEntry("memory", "Knowledge-graph memory", "Persistent notes the agent can store and recall.", "memory", (),
                 "npx", "@modelcontextprotocol/server-memory", notes="Needs Node.js."),
    CatalogEntry("docker", "Docker", "Manage containers, images, volumes and compose stacks.", "devops",
                 ("docker", "dockerfile", "container", "containers"), "uvx", "mcp-server-docker",
                 notes="Needs 'uv' and a running Docker daemon. Package name unverified - adjust via 'cloudforge mcp add'."),
    CatalogEntry("kubernetes", "Kubernetes", "Inspect pods, logs, events and deployments in a cluster.", "devops",
                 ("kubernetes", "k8s", "kubectl", "helm", "pod", "pods", "namespace"), "npx", "mcp-server-kubernetes",
                 notes="Uses your kubeconfig (current context). Needs Node.js. Package name unverified."),
    CatalogEntry("git", "Git", "Read git history, diffs and branches of a repository.", "code", ("commit", "commits", "branch", "diff"),
                 "uvx", "mcp-server-git", notes="Needs 'uv'. Package name unverified."),
    CatalogEntry("context7", "Library docs (Context7)", "Up-to-date documentation for frameworks and libraries.", "docs",
                 ("docs", "documentation", "library", "framework"), "npx", "@upstash/context7-mcp",
                 notes="Needs Node.js; sends your library query to an external service. Unverified."),
    CatalogEntry("atlassian", "Jira / Confluence", "Search and update Jira issues and Confluence pages.", "devops",
                 ("jira", "confluence", "atlassian", "ticket", "sprint"), "uvx", "mcp-atlassian",
                 fields=(EnvField("JIRA_URL", "Jira base URL"), EnvField("JIRA_USERNAME", "Jira username/email"),
                         EnvField("JIRA_API_TOKEN", "Jira API token", True),
                         EnvField("CONFLUENCE_URL", "Confluence base URL", required=False)),
                 notes="Needs 'uv'. Often needs a VPN for company instances. Unverified."),
    CatalogEntry("sequential-thinking", "Sequential thinking", "Structured step-by-step reasoning helper.", "memory", (),
                 "npx", "@modelcontextprotocol/server-sequential-thinking", notes="Needs Node.js."),
    # ---- cloud --------------------------------------------------------------------------------------------------
    CatalogEntry("aws", "AWS (CloudWatch/docs/IaC)", "AWS documentation, CloudWatch logs/metrics and infrastructure helpers (awslabs).", "cloud",
                 ("aws", "s3", "ec2", "eks", "lambda", "cloudwatch", "iam", "cloudformation", "dynamodb"), "uvx", "awslabs.cloudwatch-mcp-server",
                 fields=(EnvField("AWS_PROFILE", "AWS CLI profile name (credentials stay in ~/.aws)", required=False, default="default"),
                         EnvField("AWS_REGION", "AWS region", default="us-east-1")),
                 notes="Uses your normal AWS credential chain (profile/SSO/env). Needs 'uv'. Other awslabs servers exist (cost, docs, terraform): "
                       "'cloudforge mcp add' with the registry. Unverified."),
    CatalogEntry("azure", "Azure", "Azure resources, Monitor, storage, Key Vault, AKS (official Azure MCP).", "cloud",
                 ("azure", "aks", "keyvault", "blob", "entra", "azd"), "npx", "@azure/mcp@latest", args=("server", "start"),
                 notes="Uses 'az login' / DefaultAzureCredential - run 'az login' first. Needs Node.js. Unverified."),
     CatalogEntry("aws-docs", "AWS Documentation", "Search and read official AWS documentation (awslabs).", "cloud",
                 ("aws docs", "aws documentation", "aws reference"), "uvx", "awslabs.aws-documentation-mcp-server@latest",
                 fixed_env={"FASTMCP_LOG_LEVEL": "ERROR"}, notes="No credentials needed. Needs 'uv'. Unverified."),
     CatalogEntry("aws-iam", "AWS IAM", "Inspect IAM users, roles, groups and policies (awslabs).", "cloud",
                 ("iam", "aws iam", "policy", "role", "permissions"), "uvx", "awslabs.iam-mcp-server@latest",
                 args=("--readonly",), fields=(EnvField("AWS_PROFILE", "AWS CLI profile name", required=False, default="default"),
                                               EnvField("AWS_REGION", "AWS region", default="us-east-1")),
                 notes="Started read-only (--readonly). Uses your AWS credential chain. Needs 'uv'. Flags unverified."),
     CatalogEntry("aws-cost", "AWS Cost Explorer", "Query AWS spend and forecasts (awslabs).", "cloud",
                 ("cost", "billing", "spend", "finops", "aws cost"), "uvx", "awslabs.cost-explorer-mcp-server@latest",
                 fields=(EnvField("AWS_PROFILE", "AWS CLI profile name", required=False, default="default"),
                         EnvField("AWS_REGION", "AWS region", default="us-east-1")),
                 notes="Cost Explorer API calls can cost a little per request. Needs 'uv'. Unverified."),
     CatalogEntry("aws-eks", "Amazon EKS", "Manage and inspect EKS clusters and workloads (awslabs).", "cloud",
                 ("eks", "aws eks"), "uvx", "awslabs.eks-mcp-server@latest",
                 fields=(EnvField("AWS_PROFILE", "AWS CLI profile name", required=False, default="default"),
                         EnvField("AWS_REGION", "AWS region", default="us-east-1")),
                 notes="Runs without write/sensitive-data flags unless you edit mcp.json. Needs 'uv'. Unverified."),
     CatalogEntry("aws-terraform", "AWS Terraform helper", "Terraform/Checkov guidance and AWS provider docs (awslabs).", "cloud",
                 ("terraform", "tf", "iac", "checkov"), "uvx", "awslabs.terraform-mcp-server@latest",
                 fixed_env={"FASTMCP_LOG_LEVEL": "ERROR"}, notes="Needs 'uv'. Unverified."),
     CatalogEntry("gcloud", "Google Cloud (gcloud)", "Run gcloud operations through the official gcloud MCP server.", "cloud",
                 ("gcp", "gcloud", "google cloud", "gke", "bigquery", "cloud run"), "npx", "@google-cloud/gcloud-mcp",
                 notes="Uses your gcloud login ('gcloud auth login'). Needs Node.js. Unverified."),
     CatalogEntry("gcp-observability", "Google Cloud Observability", "Logs, metrics and traces from Cloud Logging/Monitoring/Trace.", "cloud",
                 ("cloud logging", "cloud monitoring", "stackdriver", "gcp logs", "gcp metrics"), "npx", "@google-cloud/observability-mcp",
                 notes="Uses application-default credentials ('gcloud auth application-default login'). Needs Node.js. Unverified."),
     CatalogEntry("terraform", "Terraform (HashiCorp)", "Terraform registry lookups for providers, modules and policies.", "cloud",
                 ("terraform registry", "terraform module", "terraform provider"), "npx", "@hashicorp/terraform-mcp-server",
                 notes="Registry/documentation lookups. Needs Node.js. Unverified."),
    # ---- logs / observability -----------------------------------------------------------------------------------
    CatalogEntry("datadog", "Datadog", "Search logs, metrics, monitors and incidents in Datadog.", "logs", ("datadog", "dd"),
                 "npx", "@winor30/mcp-server-datadog",
                 fields=(EnvField("DATADOG_API_KEY", "Datadog API key", True), EnvField("DATADOG_APP_KEY", "Datadog application key", True),
                         EnvField("DATADOG_SITE", "Datadog site", required=False, default="datadoghq.com")),
                 notes="Community server; keep queries narrow to save credits. Needs Node.js. Unverified."),
    CatalogEntry("opensearch", "OpenSearch", "Search indices and logs in OpenSearch / AWS OpenSearch Service.", "logs", ("opensearch", "kibana"),
                 "uvx", "opensearch-mcp-server-py",
                 fields=(EnvField("OPENSEARCH_URL", "OpenSearch URL (https://host:9200)"), EnvField("OPENSEARCH_USERNAME", "Username", required=False),
                         EnvField("OPENSEARCH_PASSWORD", "Password", True, required=False)),
                 notes="Needs 'uv'. Unverified."),
    CatalogEntry("elasticsearch", "Elasticsearch", "Search indices and logs in Elasticsearch / ELK.", "logs", ("elasticsearch", "elk", "elastic", "logstash"),
                 "npx", "@elastic/mcp-server-elasticsearch",
                 fields=(EnvField("ES_URL", "Elasticsearch URL (https://host:9200)"), EnvField("ES_API_KEY", "Elasticsearch API key", True)),
                 notes="Needs Node.js. Unverified."),
    CatalogEntry("grafana", "Grafana", "Dashboards, Loki logs and Prometheus queries through Grafana.", "logs", ("grafana", "loki", "prometheus", "promql"),
                 "uvx", "mcp-grafana",
                 fields=(EnvField("GRAFANA_URL", "Grafana URL"), EnvField("GRAFANA_API_KEY", "Grafana service-account token", True)),
                 notes="Needs 'uv'. Unverified."),
    # ---- messaging ----------------------------------------------------------------------------------------------
    CatalogEntry("kafka", "Kafka (Confluent)", "Inspect topics, consumer groups and messages in Kafka / Confluent.", "messaging",
                 ("kafka", "confluent", "topic", "topics", "consumer"), "npx", "@confluentinc/mcp-confluent",
                 fields=(EnvField("BOOTSTRAP_SERVERS", "Kafka bootstrap servers (host:9092)"), EnvField("KAFKA_API_KEY", "Kafka API key / username", True),
                         EnvField("KAFKA_API_SECRET", "Kafka API secret / password", True)),
                 notes="Needs Node.js. The server may need extra env vars for Confluent Cloud features. Unverified."),
    CatalogEntry("rabbitmq", "RabbitMQ", "Inspect queues/exchanges and publish or consume messages in RabbitMQ.", "messaging",
                 ("rabbitmq", "rabbit", "amqp", "queue", "queues", "exchange"), "uvx", "amqp-mcp-server",
                 fields=(EnvField("RABBITMQ_HOST", "RabbitMQ host", default="localhost"), EnvField("RABBITMQ_USER", "Username"),
                         EnvField("RABBITMQ_PASSWORD", "Password", True)),
                 notes="Needs 'uv'. Env var names are a best guess - adjust with 'cloudforge mcp add'. Unverified."),
    # ---- security -----------------------------------------------------------------------------------------------
    CatalogEntry("chroma", "Chroma (vector DB)", "Store and query embeddings in a Chroma vector database.", "knowledge",
                 ("chroma", "chromadb", "vector", "vectors", "embeddings", "rag"), "uvx", "chroma-mcp",
                 args=("--client-type", "persistent", "--data-dir", "${CHROMA_DATA_DIR}"),
                 fields=(EnvField("CHROMA_DATA_DIR", "Folder to keep the vector data in"),), notes="Needs 'uv'. Unverified."),
    CatalogEntry("qdrant", "Qdrant (vector DB)", "Store and semantically search information in Qdrant.", "knowledge", ("qdrant",),
                 "uvx", "mcp-server-qdrant",
                 fields=(EnvField("QDRANT_URL", "Qdrant URL (http://localhost:6333)"), EnvField("QDRANT_API_KEY", "Qdrant API key", True, required=False),
                         EnvField("COLLECTION_NAME", "Collection name", default="cloudforge")),
                 notes="Needs 'uv'. Unverified."),
    CatalogEntry("semgrep", "Semgrep (static analysis)", "Scan code for security issues and bad patterns.", "security",
                 ("semgrep", "sast", "vulnerability", "vulnerabilities"), "uvx", "semgrep-mcp", notes="Needs 'uv'. Scans local code. Unverified."),
]}  # fmt: skip

GROUP_KEYWORDS: dict[str, tuple[str, ...]] = {
    "database": ("database", "databases", "db", "sql", "nosql"),
    "spreadsheet": ("excel", "xlsx", "spreadsheet", "workbook", "worksheet"),
    "web": ("website", "webpage", "browse", "scrape", "crawl"),
    "devops": ("deploy", "deployment", "cluster", "devops"),
    "cloud": ("cloud",),
    "logs": ("logs", "logging", "observability", "apm", "tracing"),
    "messaging": ("messaging", "broker", "mq", "streaming"),
    "security": ("security", "pentest", "scan"),
}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_+#.-]+", text.lower()))


def match_intent(goal: str) -> tuple[str, list[CatalogEntry]]:
    """Cheap local (zero-token) guess at which catalog capability a goal needs.

    Returns ``(reason, entries)``. A specific product word (``mongo``) wins; otherwise a generic group word
    (``database``) returns every entry in that group so the user can choose.
    """
    words = _words(goal)
    specific = [e for e in CATALOG.values() if words & set(e.keywords)]
    if specific:
        return "mentions " + "/".join(sorted(words & {k for e in specific for k in e.keywords})), specific
    for group, kws in GROUP_KEYWORDS.items():
        hit = words & set(kws)
        if hit:
            return f"mentions {'/'.join(sorted(hit))}", [e for e in CATALOG.values() if e.group == group]
    return "", []


def search_catalog(query: str) -> list[CatalogEntry]:
    q = _words(query)
    scored = []
    for e in CATALOG.values():
        hay = _words(f"{e.id} {e.name} {e.description} {' '.join(e.keywords)} {e.group}")
        score = len(q & hay)
        if score:
            scored.append((score, e))
    return [e for _, e in sorted(scored, key=lambda t: -t[0])]
