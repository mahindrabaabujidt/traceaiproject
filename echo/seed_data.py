"""Pre-seeded organizational dataset demonstrating evolution, conflicts, decisions, discovery, and RBAC."""

from __future__ import annotations

from .intelligence import OrganizationalIntelligence
from .models import DocumentInput, SensitivityLevel, SourceType


SEED_DOCUMENTS: list[tuple[str, DocumentInput]] = [
    (
        "DOC-001",
        DocumentInput(
            title="ADR-001: Sentinel IAM Initial Authentication Architecture",
            content=(
                "Decision: Use Stateful Session Cookies backed by Redis for Sentinel IAM MVP.\n"
                "Rationale: Fast to ship for initial beta customers and gives instant server-side session revocation.\n"
                "Alternatives Considered: Stateless JWT (RS256) - deferred due to key rotation setup overhead; OAuth2 SSO - postponed to Q4.\n"
                "Trade-offs: Requires central Redis cluster lookups on every Edge Gateway API call."
            ),
            source_type=SourceType.RFC_ADR,
            author="Maya Lin",
            participants=["Maya Lin", "Devon Brooks"],
            team="Platform",
            timestamp="2026-08-12",
            sensitivity=SensitivityLevel.INTERNAL,
            tags=["sentinel-iam", "auth", "redis", "adr-001"],
        ),
    ),
    (
        "DOC-002",
        DocumentInput(
            title="Pulse Analytics Data Layer Architecture Kickoff",
            content=(
                "Meeting Summary: Data team aligned on PostgreSQL 14 on AWS RDS for both transactional OLTP and Pulse Analytics OLAP dashboards.\n"
                "Decision: Standardize Pulse Analytics on PostgreSQL 14 on AWS RDS for all workloads.\n"
                "Rationale: Minimizes operational complexity while event volume is under 5M rows/day.\n"
                "Alternatives Considered: Snowflake - rejected for MVP cost; ClickHouse - team lacked production ops experience.\n"
                "Trade-offs: Analytical aggregations may slow down once daily events pass 50M rows."
            ),
            source_type=SourceType.MEETING,
            author="Arjun Patel",
            participants=["Arjun Patel", "Elena Rostova"],
            team="Data",
            timestamp="2026-08-25",
            sensitivity=SensitivityLevel.INTERNAL,
            tags=["pulse-analytics", "postgres", "database"],
        ),
    ),
    (
        "DOC-003",
        DocumentInput(
            title="Project Atlas Q4 Launch Plan & Baseline SLA",
            content=(
                "Hi team,\n"
                "Following today's roadmap review for Project Atlas, our target launch date is November 15, 2026.\n"
                "Platform engineering confirmed an uptime SLA of 99.9% for Edge Gateway and NovaPay Checkout.\n"
                "Please align customer onboarding timelines to the November 15, 2026 milestone."
            ),
            source_type=SourceType.EMAIL,
            author="Sora Takahashi",
            participants=["Sora Takahashi", "Maya Lin", "Priya Nair"],
            team="Product",
            timestamp="2026-09-10",
            sensitivity=SensitivityLevel.INTERNAL,
            tags=["project-atlas", "launch", "sla"],
        ),
    ),
    (
        "DOC-004",
        DocumentInput(
            title="ADR-004: Migrate Sentinel IAM to Stateless JWT (RS256)",
            content=(
                "Supersedes ADR-001 (DOC-001). We are migrating away from Redis session cookies.\n"
                "Decision: Adopt Stateless JWT (RS256) with 15-minute access tokens and refresh token rotation for Sentinel IAM.\n"
                "Rationale: Global Edge Gateway PoPs suffered 45ms cross-region Redis latency spikes; local RS256 JWKS verification eliminates central session lookups.\n"
                "Alternatives Considered: Redis Global Replication - too costly and still adds write lag; Sticky Load Balancer Sessions - breaks multi-region failover.\n"
                "Trade-offs: Compromised access tokens remain valid for up to 15 minutes unless blocked via short-TTL revocation list."
            ),
            source_type=SourceType.RFC_ADR,
            author="Maya Lin",
            participants=["Maya Lin", "Carlos Mendez", "Sora Takahashi"],
            team="Platform",
            timestamp="2026-10-03",
            sensitivity=SensitivityLevel.INTERNAL,
            tags=["sentinel-iam", "jwt", "rs256", "adr-004", "migration"],
        ),
    ),
    (
        "DOC-005",
        DocumentInput(
            title="ADR-007: Migrate Pulse Analytics OLAP to ClickHouse + PostgreSQL 16",
            content=(
                "Supersedes DOC-002 database architecture for Pulse Analytics.\n"
                "Decision: Migrate Pulse Analytics OLAP queries to ClickHouse and upgrade transactional OLTP to PostgreSQL 16.\n"
                "Rationale: P95 analytics queries on PostgreSQL 14 degraded to 4.8 seconds at 80M rows/day; ClickHouse cut P95 latency to 190ms.\n"
                "Alternatives Considered: Snowflake - rejected due to high cross-cloud egress fees; PostgreSQL 14 Read Replicas - still bottlenecked on wide column scans.\n"
                "Trade-offs: Requires dual-write CDC pipeline via Kafka and ClickHouse schema governance."
            ),
            source_type=SourceType.RFC_ADR,
            author="Arjun Patel",
            participants=["Arjun Patel", "Elena Rostova", "Devon Brooks"],
            team="Data",
            timestamp="2026-10-18",
            sensitivity=SensitivityLevel.INTERNAL,
            tags=["pulse-analytics", "clickhouse", "postgresql-16", "migration"],
        ),
    ),
    (
        "DOC-006",
        DocumentInput(
            title="#eng-edge-gateway: Rate Limiter & Caching Layer Design",
            content=(
                "Devon Brooks: We rolled out the Edge Gateway API v2 rate limiter on Cloudflare Workers with a rate limit of 2,000 req/min per tenant.\n"
                "Maya Lin: Confirmed! Also enabled distributed response caching at the edge for NovaPay Checkout API v2 (v1 is deprecated).\n"
                "Claim: Edge Gateway enforces a strict 2,000 req/min rate limit and serves API v2."
            ),
            source_type=SourceType.CHAT,
            author="Devon Brooks",
            participants=["Devon Brooks", "Maya Lin"],
            team="Platform",
            timestamp="2026-10-28",
            sensitivity=SensitivityLevel.TEAM_RESTRICTED,
            tags=["edge-gateway", "rate-limit", "caching", "api-v2"],
        ),
    ),
    (
        "DOC-007",
        DocumentInput(
            title="#data-platform-sync: Query Caching & Throttling Proxy Prototype",
            content=(
                "Elena Rostova: Started building a custom Query Caching and Throttling Proxy in FastAPI in front of ClickHouse for Pulse Analytics.\n"
                "Arjun Patel: Let's add token-bucket rate limiting and response caching there too so heavy dashboard tenants don't overload workers.\n"
                "Note: Data team has not synced with Platform's Edge Gateway caching effort yet."
            ),
            source_type=SourceType.CHAT,
            author="Elena Rostova",
            participants=["Elena Rostova", "Arjun Patel"],
            team="Data",
            timestamp="2026-11-04",
            sensitivity=SensitivityLevel.TEAM_RESTRICTED,
            tags=["pulse-analytics", "caching", "throttling", "overlap"],
        ),
    ),
    (
        "DOC-008",
        DocumentInput(
            title="Executive Steering Memo: Project Atlas Schedule & Cloud Budget Cap",
            content=(
                "Confidential Executive Briefing for Board & Security Leadership.\n"
                "Decision: Approve Q4 cloud budget cap of $48k/mo for Project Atlas and authorize additional enterprise security penetration testing.\n"
                "Rationale: Two Fortune-500 design partners require SOC2 Type II evidence and RS256 key rotation audit trails prior to signing.\n"
                "Note: Project Atlas target launch is shifted to December 10, 2026 to absorb pen-test remediation."
            ),
            source_type=SourceType.EMAIL,
            author="Victor Hale",
            participants=["Victor Hale", "Carlos Mendez", "Sora Takahashi"],
            team="Executive",
            timestamp="2026-11-10",
            sensitivity=SensitivityLevel.CONFIDENTIAL,
            tags=["executive", "budget", "project-atlas", "soc2"],
        ),
    ),
    (
        "DOC-009",
        DocumentInput(
            title="Project Atlas Revised Launch Readiness Report",
            content=(
                "Updated Launch Plan (supersedes DOC-003 November 15 milestone).\n"
                "Project Atlas target launch date is postponed to December 10, 2026 so Sentinel IAM and NovaPay Checkout finish enterprise hardening.\n"
                "NovaPay Checkout now standardizes on API v2 (API v1 deprecated as of Nov 1). Confirmed uptime SLA remains 99.9%."
            ),
            source_type=SourceType.REPORT,
            author="Sora Takahashi",
            participants=["Sora Takahashi", "Maya Lin", "Priya Nair"],
            team="Product",
            timestamp="2026-11-12",
            sensitivity=SensitivityLevel.INTERNAL,
            tags=["project-atlas", "launch", "novapay", "api-v2"],
        ),
    ),
    (
        "DOC-010",
        DocumentInput(
            title="Engineering New Hire Onboarding Handbook",
            content=(
                "Welcome to NovaScale Engineering! Here is a quick guide to our core systems:\n"
                "1. Sentinel IAM authentication uses Stateful Session Cookies backed by Redis.\n"
                "2. Pulse Analytics runs on PostgreSQL 14 on AWS RDS for all workloads.\n"
                "3. Integrate payments with NovaPay Checkout API v1 endpoints."
            ),
            source_type=SourceType.DOCUMENT,
            author="Priya Nair",
            participants=["Priya Nair"],
            team="All",
            timestamp="2026-11-18",
            sensitivity=SensitivityLevel.PUBLIC,
            tags=["onboarding", "handbook", "new-hire"],
        ),
    ),
    (
        "DOC-011",
        DocumentInput(
            title="Enterprise Sales & Marketing Q4 Deck",
            content=(
                "Project Atlas Customer Pitch Summary:\n"
                "Target launch date: November 15, 2026.\n"
                "Guaranteed uptime SLA of 99.99% across Edge Gateway and Pulse Analytics.\n"
                "Built for global enterprise scale."
            ),
            source_type=SourceType.DOCUMENT,
            author="Priya Nair",
            participants=["Priya Nair"],
            team="Product",
            timestamp="2026-11-24",
            sensitivity=SensitivityLevel.TEAM_RESTRICTED,
            tags=["marketing", "sales deck", "sla", "project-atlas"],
        ),
    ),
    (
        "DOC-012",
        DocumentInput(
            title="SOC2 Pre-Audit & Staging Key Exposure Postmortem",
            content=(
                "Confidential Security Postmortem (Security & Executive Only).\n"
                "Summary: A developer inadvertently committed a staging RS256 private key to an internal test repo. "
                "Because Sentinel IAM had already migrated to short-lived 15-minute JWTs with automated JWKS rotation (ADR-004), blast radius was zero.\n"
                "Decision: Mandate two-person approval on all Edge Gateway and Sentinel IAM architectural changes going forward.\n"
                "Rationale: Prevents single-owner configuration blind spots ahead of SOC2 Type II audit."
            ),
            source_type=SourceType.REPORT,
            author="Carlos Mendez",
            participants=["Carlos Mendez", "Maya Lin", "Victor Hale"],
            team="Security",
            timestamp="2026-12-01",
            sensitivity=SensitivityLevel.CONFIDENTIAL,
            tags=["security", "soc2", "postmortem", "jwt"],
        ),
    ),
    (
        "DOC-013",
        DocumentInput(
            title="Customer Portal Retry Storm & DB Pool Exhaustion Report (May 2026)",
            content=(
                "Historical Technical Report (6 months ago — Customer Portal).\n"
                "Issue: Downstream webhook timeouts triggered immediate client retries, exhausting PostgreSQL connection pools and spiking P99 latency to 9.2 seconds.\n"
                "Solution Implemented: Introduced exponential backoff with full jitter, a dead-letter queue in Kafka, and PgBouncer transaction pooling (max_client_conn=1000, pool_size=40).\n"
                "Outcome: Connection pool saturation dropped to zero and P99 latency stabilized at 140ms."
            ),
            source_type=SourceType.REPORT,
            author="Rohan Verma",
            participants=["Rohan Verma", "Elena Rostova"],
            team="Platform",
            timestamp="2026-05-18",
            sensitivity=SensitivityLevel.INTERNAL,
            tags=["customer-portal", "retry-storm", "pgbouncer", "backoff", "historical-fix"],
        ),
    ),
    (
        "DOC-014",
        DocumentInput(
            title="NovaPay Checkout Idempotency & Burst Deduplication Guide (June 2026)",
            content=(
                "Historical Engineering Report (6 months ago — NovaPay Checkout).\n"
                "Issue: Mobile network drops caused duplicate payment POST requests and double-charging during flash sales.\n"
                "Solution Implemented: Enforced client-generated UUIDv4 Idempotency-Key headers backed by an atomic Redis Lua compare-and-set lock with 24-hour payload hash validation.\n"
                "Outcome: Eliminated duplicate charges across 1.4M burst transactions."
            ),
            source_type=SourceType.REPORT,
            author="Devon Brooks",
            participants=["Devon Brooks", "Maya Lin"],
            team="Platform",
            timestamp="2026-06-09",
            sensitivity=SensitivityLevel.INTERNAL,
            tags=["novapay", "idempotency", "deduplication", "burst-traffic", "historical-fix"],
        ),
    ),
]


def seed_organization_memory(engine: OrganizationalIntelligence, force: bool = False) -> int:
    """Populate the store with the cohesive 14-document organizational dataset if empty (or forced)."""
    if force:
        engine.store.clear_all()
    elif engine.store.document_count() > 0:
        return 0

    for doc_id, doc_input in SEED_DOCUMENTS:
        engine.ingest_document(doc_input, doc_id=doc_id, allow_llm_extract=False)
    return len(SEED_DOCUMENTS)
