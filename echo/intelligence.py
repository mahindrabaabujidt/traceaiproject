"""Core organizational intelligence: ingestion, graph construction, decisions, conflicts, evolution, and discovery."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from .llm import HybridLLMClient
from .models import (
    ActionItemRecord,
    AlternativeOption,
    BriefingResponse,
    ClaimRecord,
    ConflictRecord,
    DecisionRecord,
    DiscoveryInsight,
    DocumentInput,
    DocumentRecord,
    GraphEdge,
    GraphNode,
    ROLE_PROFILES,
    SensitivityLevel,
    SourceType,
    UserRole,
)
from .store import MemoryStore, can_role_access


KNOWN_PROJECTS = [
    "TRACE",
    "Project Atlas",
    "Project Echo",
    "NovaPay Checkout",
    "Pulse Analytics",
    "Sentinel IAM",
    "Edge Gateway",
    "Customer Portal",
]

KNOWN_TECHNOLOGIES = [
    "PostgreSQL 14",
    "PostgreSQL 16",
    "PostgreSQL",
    "ClickHouse",
    "Redis",
    "JWT",
    "RS256",
    "OAuth2",
    "Session Cookies",
    "Kafka",
    "FastAPI",
    "GraphQL",
    "REST API",
    "Kubernetes",
    "AWS RDS",
    "Cloudflare Workers",
    "Terraform",
    "OpenTelemetry",
    "Vector Search",
    "Snowflake",
]

EVOLUTION_VERBS = (
    "supersede",
    "superseded",
    "replace",
    "replaced",
    "migrat",
    "deprecat",
    "moved from",
    "move away",
    "switch from",
    "switched to",
    "updated to",
    "revised",
    "postponed",
    "pushed to",
    "shifted to",
    "no longer",
    "sunset",
)


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return cleaned[:48] or "item"


def _make_id(prefix: str, seed: str) -> str:
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8].upper()
    return f"{prefix}-{digest}"


def _normalize_value(val: str) -> str:
    return re.sub(r"\s+", " ", val.strip().lower())


def _values_conflict(a: str, b: str) -> bool:
    na, nb = _normalize_value(a), _normalize_value(b)
    if na == nb:
        return False
    # If one is a strict clarifying subset with >70% token overlap and no differing numbers/dates, treat as compatible
    nums_a = set(re.findall(r"\d+(?:\.\d+)?", na))
    nums_b = set(re.findall(r"\d+(?:\.\d+)?", nb))
    if nums_a != nums_b and (nums_a or nums_b):
        return True
    tokens_a = set(re.findall(r"[a-z0-9]+", na))
    tokens_b = set(re.findall(r"[a-z0-9]+", nb))
    if not tokens_a or not tokens_b:
        return True
    overlap = len(tokens_a & tokens_b) / max(len(tokens_a), len(tokens_b))
    return overlap < 0.72


class OrganizationalIntelligence:
    """Orchestrates document ingestion, Knowledge Graph updates, conflict detection, memory evolution, and discovery."""

    def __init__(self, store: MemoryStore, llm: HybridLLMClient) -> None:
        self.store = store
        self.llm = llm

    def _next_doc_id(self) -> str:
        count = self.store.document_count() + 1
        return f"DOC-{count:03d}"

    def ingest_document(
        self,
        doc_input: DocumentInput,
        doc_id: str | None = None,
        allow_llm_extract: bool = True,
    ) -> dict[str, Any]:
        assigned_id = doc_id or self._next_doc_id()
        llm_data = self.llm.extract_structured_memory(doc_input) if allow_llm_extract else None

        summary = self._extract_summary(doc_input, llm_data)
        doc_record = DocumentRecord(
            id=assigned_id,
            title=doc_input.title,
            content=doc_input.content,
            summary=summary,
            source_type=doc_input.source_type,
            author=doc_input.author,
            participants=doc_input.participants,
            team=doc_input.team,
            timestamp=doc_input.timestamp,
            sensitivity=doc_input.sensitivity,
            tags=doc_input.tags,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        self.store.save_document(doc_record)

        # 1. Extract entities & build graph nodes/edges
        entities = self._extract_entities(doc_record, llm_data)
        self._update_graph_for_document(doc_record, entities)

        # 2. Extract structured claims + run Memory Evolution & Conflict Detection
        extracted_claims = self._extract_claims(doc_record, entities, llm_data)
        evolution_events: list[dict[str, Any]] = []
        detected_conflicts: list[ConflictRecord] = []

        for claim in extracted_claims:
            evos, confs = self._reconcile_claim(claim, doc_record)
            self.store.save_claim(claim)
            evolution_events.extend(evos)
            detected_conflicts.extend(confs)

        # 3. Extract Decision Intelligence record if applicable
        decision = self._extract_decision(doc_record, entities, llm_data)
        if decision:
            self._reconcile_decision(decision)
            self.store.save_decision(decision)
            self._link_decision_to_graph(decision)

        # 4. Extract Action Items & Follow-Ups for productivity tracking
        actions = self._extract_action_items(doc_record, entities, llm_data)
        for act in actions:
            self.store.save_action_item(act)

        return {
            "document": doc_record,
            "entities_extracted": entities,
            "claims_extracted": extracted_claims,
            "decision_extracted": decision,
            "actions_extracted": actions,
            "evolution_events": evolution_events,
            "conflicts_detected": detected_conflicts,
        }

    def _extract_summary(self, doc: DocumentInput, llm_data: dict[str, Any] | None) -> str:
        if llm_data and isinstance(llm_data.get("summary"), str) and llm_data["summary"].strip():
            return llm_data["summary"].strip()
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", doc.content.strip()) if len(s.strip()) > 20]
        if sentences:
            return " ".join(sentences[:2])[:280]
        return doc.content.strip()[:240]

    def _extract_entities(self, doc: DocumentRecord, llm_data: dict[str, Any] | None) -> dict[str, list[str]]:
        text = f"{doc.title}\n{doc.content}"
        lower = text.lower()

        projects = [p for p in KNOWN_PROJECTS if p.lower() in lower]
        projects.sort(key=lambda p: (p.lower() not in doc.title.lower(), lower.find(p.lower())))
        # Also catch "Project <Name>" patterns
        for match in re.findall(r"\bProject\s+[A-Z][A-Za-z0-9_-]{2,20}\b", text):
            if match not in projects:
                projects.append(match)

        technologies = [t for t in KNOWN_TECHNOLOGIES if t.lower() in lower]
        people: list[str] = []
        for person in [doc.author, *doc.participants]:
            p = person.strip()
            if p and p != "Unknown" and p not in people:
                people.append(p)

        # Catch mentioned Full Names (First Last) that look like teammates
        for name in re.findall(r"\b([A-Z][a-z]{2,14}\s+[A-Z][a-z]{2,15})\b", doc.content):
            if name not in projects and name not in people and not name.startswith(("Project ", "Phase ", "Section ", "Quarter ")):
                if any(w in name for w in ("Platform", "Data", "Product", "Security", "Executive", "Cloud", "Service", "Gateway", "Checkout", "Analytics", "Portal", "Decision", "Memory", "Launch", "Incident")):
                    continue
                people.append(name)

        if llm_data:
            for key, bucket in (("projects", projects), ("technologies", technologies), ("people", people)):
                for item in llm_data.get(key, []) or []:
                    if isinstance(item, str) and item.strip() and item.strip() not in bucket:
                        bucket.append(item.strip())

        if not projects:
            projects.append(f"{doc.team} Core" if doc.team != "All" else "General Operations")

        return {
            "projects": projects[:6],
            "technologies": technologies[:8],
            "people": people[:8],
            "teams": [doc.team] if doc.team else ["All"],
        }

    def _update_graph_for_document(self, doc: DocumentRecord, entities: dict[str, list[str]]) -> None:
        doc_node_id = f"doc:{doc.id}"
        self.store.upsert_node(
            GraphNode(
                id=doc_node_id,
                label=f"{doc.id}: {doc.title[:36]}",
                node_type="document",
                properties={
                    "doc_id": doc.id,
                    "title": doc.title,
                    "source_type": doc.source_type.value,
                    "timestamp": doc.timestamp,
                    "team": doc.team,
                    "sensitivity": doc.sensitivity.value,
                },
            )
        )

        team_node_id = f"team:{_slug(doc.team)}"
        self.store.upsert_node(
            GraphNode(
                id=team_node_id,
                label=f"{doc.team} Team",
                node_type="team",
                properties={"team": doc.team},
            )
        )
        self.store.upsert_edge(
            GraphEdge(
                id=_make_id("E", f"{doc_node_id}-team-{team_node_id}"),
                source=doc_node_id,
                target=team_node_id,
                relation="BELONGS_TO",
                doc_id=doc.id,
                timestamp=doc.timestamp,
            )
        )

        for idx, person in enumerate(entities["people"]):
            p_id = f"person:{_slug(person)}"
            self.store.upsert_node(
                GraphNode(id=p_id, label=person, node_type="person", properties={"name": person})
            )
            rel = "AUTHORED" if person == doc.author or idx == 0 else "PARTICIPATED_IN"
            self.store.upsert_edge(
                GraphEdge(
                    id=_make_id("E", f"{p_id}-{rel}-{doc_node_id}"),
                    source=p_id,
                    target=doc_node_id,
                    relation=rel,
                    doc_id=doc.id,
                    timestamp=doc.timestamp,
                )
            )
            if person == doc.author:
                self.store.upsert_edge(
                    GraphEdge(
                        id=_make_id("E", f"{p_id}-member-{team_node_id}"),
                        source=p_id,
                        target=team_node_id,
                        relation="MEMBER_OF",
                        doc_id=doc.id,
                        timestamp=doc.timestamp,
                    )
                )

        for proj in entities["projects"]:
            proj_id = f"project:{_slug(proj)}"
            self.store.upsert_node(
                GraphNode(id=proj_id, label=proj, node_type="project", properties={"name": proj})
            )
            self.store.upsert_edge(
                GraphEdge(
                    id=_make_id("E", f"{doc_node_id}-mentions-{proj_id}"),
                    source=doc_node_id,
                    target=proj_id,
                    relation="ABOUT_PROJECT",
                    doc_id=doc.id,
                    timestamp=doc.timestamp,
                )
            )
            self.store.upsert_edge(
                GraphEdge(
                    id=_make_id("E", f"{team_node_id}-works-{proj_id}"),
                    source=team_node_id,
                    target=proj_id,
                    relation="WORKS_ON",
                    doc_id=doc.id,
                    timestamp=doc.timestamp,
                )
            )

        for tech in entities["technologies"]:
            tech_id = f"tech:{_slug(tech)}"
            self.store.upsert_node(
                GraphNode(id=tech_id, label=tech, node_type="technology", properties={"name": tech})
            )
            for proj in entities["projects"][:2]:
                proj_id = f"project:{_slug(proj)}"
                self.store.upsert_edge(
                    GraphEdge(
                        id=_make_id("E", f"{proj_id}-uses-{tech_id}-{doc.id}"),
                        source=proj_id,
                        target=tech_id,
                        relation="USES_TECH",
                        doc_id=doc.id,
                        timestamp=doc.timestamp,
                    )
                )

    def _extract_claims(
        self,
        doc: DocumentRecord,
        entities: dict[str, list[str]],
        llm_data: dict[str, Any] | None,
    ) -> list[ClaimRecord]:
        claims: list[ClaimRecord] = []
        primary_project = entities["projects"][0]

        if llm_data and isinstance(llm_data.get("claims"), list):
            for idx, item in enumerate(llm_data["claims"][:6]):
                if not isinstance(item, dict):
                    continue
                subj = str(item.get("subject", primary_project)).strip() or primary_project
                pred = str(item.get("predicate", "specification")).strip().lower().replace(" ", "_")
                val = str(item.get("value", "")).strip()
                stmt = str(item.get("statement", f"{subj} {pred}: {val}")).strip()
                if val:
                    claims.append(
                        ClaimRecord(
                            id=_make_id("CLM", f"{doc.id}-{idx}-{subj}-{pred}-{val}"),
                            subject=subj,
                            predicate=pred,
                            value=val,
                            statement=stmt,
                            status="active",
                            valid_from=doc.timestamp,
                            doc_id=doc.id,
                            doc_title=doc.title,
                            author=doc.author,
                            team=doc.team,
                            sensitivity=doc.sensitivity,
                            confidence=0.92,
                        )
                    )
            if claims:
                return claims

        # Deterministic structured claim extraction across common organizational predicates
        text = f"{doc.title}. {doc.content}"
        lower = text.lower()
        candidates: list[tuple[str, str, str, str]] = []

        # 1. Launch / Target Date claims
        date_match = re.search(
            r"(?:launch date|target launch|ga release|ship date|go-live|deadline|launch target)"
            r"[^.\n]{0,45}?\b("
            r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}(?:,\s*\d{4})?"
            r"|Q[1-4]\s*\d{4}"
            r"|\d{4}-\d{2}-\d{2}"
            r")",
            text,
            flags=re.IGNORECASE,
        )
        if date_match:
            val = date_match.group(1).strip()
            candidates.append((primary_project, "launch_date", val, f"{primary_project} target launch date is {val}."))

        # 2. Authentication protocol claims
        if any(k in lower for k in ("auth", "token", "jwt", "session cookie", "oauth")):
            if "jwt" in lower and ("rs256" in lower or "stateless" in lower):
                val = "Stateless JWT (RS256) with short-lived access tokens + refresh rotation"
            elif "session cookie" in lower or ("redis" in lower and "session" in lower):
                val = "Stateful Session Cookies backed by Redis"
            elif "oauth2" in lower:
                val = "OAuth2 SSO"
            else:
                val = ""
            if val:
                subj = "Sentinel IAM" if "sentinel" in lower else primary_project
                candidates.append((subj, "auth_protocol", val, f"{subj} authentication uses {val}."))

        # 3. Primary database / analytics engine claims
        if any(k in lower for k in ("database", "olap", "oltp", "warehouse", "postgres", "clickhouse", "snowflake")):
            if "clickhouse" in lower and "postgres" in lower:
                val = "ClickHouse for OLAP analytics + PostgreSQL 16 for OLTP"
            elif "snowflake" in lower:
                val = "Snowflake data warehouse"
            elif "postgresql 14" in lower or "postgres 14" in lower:
                val = "PostgreSQL 14 on AWS RDS (all workloads)"
            elif "postgresql 16" in lower or "postgres 16" in lower:
                val = "PostgreSQL 16"
            else:
                val = ""
            if val:
                subj = "Pulse Analytics" if "pulse" in lower or "analytics" in lower else primary_project
                candidates.append((subj, "database_architecture", val, f"{subj} database standard is {val}."))

        # 4. API SLA / latency / rate limit claims
        sla_match = re.search(
            r"(?:uptime|sla|availability)\s*(?:of|is|target|:)?\s*(\d{2,3}(?:\.\d+)?%)",
            text,
            flags=re.IGNORECASE,
        )
        if sla_match:
            val = sla_match.group(1)
            candidates.append((primary_project, "uptime_sla", val, f"{primary_project} uptime SLA commitment is {val}."))

        rate_match = re.search(
            r"(?:rate limit|throttle|quota)\s*(?:of|at|is|:)?\s*(\d[\d,]*\s*(?:req/min|rpm|req/sec|rps))",
            text,
            flags=re.IGNORECASE,
        )
        if rate_match:
            val = rate_match.group(1)
            subj = "Edge Gateway" if "edge gateway" in lower else primary_project
            candidates.append((subj, "api_rate_limit", val, f"{subj} API rate limit is {val}."))

        # 5. API Versioning / Deprecation claims
        api_ver = re.search(r"\b(API\s*v[1-9]|/v[1-9]/)\b", text, flags=re.IGNORECASE)
        if api_ver and any(k in lower for k in ("endpoint", "version", "deprecat", "sdk", "checkout", "gateway")):
            ver_str = api_ver.group(1).upper()
            if "deprecat" in lower and "v1" in lower and "v2" in lower:
                val = "API v2 (v1 deprecated)"
            else:
                val = ver_str
            subj = "NovaPay Checkout" if "novapay" in lower else primary_project
            candidates.append((subj, "api_version", val, f"{subj} active API interface is {val}."))

        # 6. Budget / Headcount / Cost Cap claims
        budget_match = re.search(
            r"(?:budget|cloud spend|cap|allocation)\s*(?:of|is|capped at|approved at|:)?\s*(\$\d[\d,.]*[kKmM]?(?:/mo|/month|/yr|/year)?)",
            text,
            flags=re.IGNORECASE,
        )
        if budget_match:
            val = budget_match.group(1)
            candidates.append((primary_project, "budget_allocation", val, f"{primary_project} approved budget is {val}."))

        # 7. Explicit key-value Claim lines if provided in user-pasted docs (e.g. "Policy: ..." or "Decision: ...")
        kv_matches = re.findall(
            r"^(?:Claim|Fact|Policy|Standard|Owner|Deadline|Status)\s*:\s*(.+)$",
            doc.content,
            flags=re.IGNORECASE | re.MULTILINE,
        )
        for idx, line in enumerate(kv_matches[:2]):
            clean_line = line.strip().rstrip(".")
            if len(clean_line) > 5:
                candidates.append(
                    (primary_project, f"stated_policy_{idx+1}", clean_line, f"{primary_project}: {clean_line}")
                )

        # Ensure at least one semantic claim for custom documents
        if not candidates:
            summary_val = self._extract_summary(doc, None)[:140]
            candidates.append((primary_project, "key_update", summary_val, summary_val))

        deduped: list[ClaimRecord] = []
        seen_keys: set[tuple[str, str]] = set()
        for idx, (subj, pred, val, stmt) in enumerate(candidates):
            key = (subj.lower(), pred.lower())
            if key in seen_keys:
                continue
            seen_keys.add(key)
            deduped.append(
                ClaimRecord(
                    id=_make_id("CLM", f"{doc.id}-{idx}-{subj}-{pred}-{val}"),
                    subject=subj,
                    predicate=pred,
                    value=val,
                    statement=stmt,
                    status="active",
                    valid_from=doc.timestamp,
                    doc_id=doc.id,
                    doc_title=doc.title,
                    author=doc.author,
                    team=doc.team,
                    sensitivity=doc.sensitivity,
                    confidence=0.86,
                )
            )
        return deduped

    def _has_supersession_intent(self, doc: DocumentRecord) -> bool:
        lower = f"{doc.title} {doc.content}".lower()
        if any(verb in lower for verb in EVOLUTION_VERBS):
            return True
        if doc.source_type in (SourceType.RFC_ADR, SourceType.REPORT) and (
            "adr-" in lower or "v2" in lower or "update" in lower or "revision" in lower
        ):
            return True
        return False

    def _is_stale_reference_doc(self, doc: DocumentRecord) -> bool:
        lower = f"{doc.title} {' '.join(doc.tags)}".lower()
        return any(k in lower for k in ("onboarding", "handbook", "playbook", "wiki", "marketing", "sales deck", "faq"))

    def _reconcile_claim(
        self, new_claim: ClaimRecord, new_doc: DocumentRecord
    ) -> tuple[list[dict[str, Any]], list[ConflictRecord]]:
        existing_claims, _ = self.store.list_claims(None)
        same_topic = [
            c
            for c in existing_claims
            if c.id != new_claim.id
            and c.subject.lower() == new_claim.subject.lower()
            and c.predicate.lower() == new_claim.predicate.lower()
            and c.status in ("active", "contested")
        ]
        evolutions: list[dict[str, Any]] = []
        conflicts: list[ConflictRecord] = []
        supersede_intent = self._has_supersession_intent(new_doc)

        for old in same_topic:
            if not _values_conflict(old.value, new_claim.value):
                continue

            # If the new doc is a stale reference/wiki/marketing deck repeating an old/different fact after an active ADR
            if self._is_stale_reference_doc(new_doc) and old.valid_from <= new_claim.valid_from:
                sev = "high" if new_claim.predicate in ("launch_date", "auth_protocol", "uptime_sla", "api_version") else "medium"
                conflict = ConflictRecord(
                    id=_make_id("CNF", f"{old.id}-{new_claim.id}"),
                    subject=new_claim.subject,
                    predicate=new_claim.predicate,
                    severity=sev,
                    description=(
                        f"Reference doc '{new_doc.title}' ({new_doc.timestamp}) states '{new_claim.value}', "
                        f"which conflicts with active record '{old.doc_title}' ({old.valid_from}) stating '{old.value}'."
                    ),
                    claim_a_id=old.id,
                    claim_b_id=new_claim.id,
                    claim_a=old,
                    claim_b=new_claim,
                    status="open",
                    detected_at=datetime.now(timezone.utc).isoformat(),
                )
                self.store.save_conflict(conflict)
                self._add_conflict_edge(old, new_claim)
                conflicts.append(conflict)
                continue

            # If newer doc intentionally supersedes older claim (evolution)
            if supersede_intent and new_claim.valid_from >= old.valid_from:
                self.store.update_claim_status(
                    old.id,
                    status="superseded",
                    valid_to=new_claim.valid_from,
                    superseded_by=new_claim.id,
                )
                self.store.upsert_edge(
                    GraphEdge(
                        id=_make_id("E", f"supersedes-{new_doc.id}-{old.doc_id}"),
                        source=f"doc:{new_doc.id}",
                        target=f"doc:{old.doc_id}",
                        relation="SUPERSEDES",
                        doc_id=new_doc.id,
                        timestamp=new_doc.timestamp,
                        properties={"subject": new_claim.subject, "predicate": new_claim.predicate},
                    )
                )
                evolutions.append(
                    {
                        "subject": new_claim.subject,
                        "predicate": new_claim.predicate,
                        "old_value": old.value,
                        "new_value": new_claim.value,
                        "old_doc_id": old.doc_id,
                        "new_doc_id": new_claim.doc_id,
                    }
                )
            else:
                # Contradictory claim without explicit supersession -> flag Conflict!
                sev = "high" if new_claim.predicate in ("launch_date", "auth_protocol", "uptime_sla", "budget_allocation", "database_architecture") else "medium"
                conflict = ConflictRecord(
                    id=_make_id("CNF", f"{old.id}-{new_claim.id}"),
                    subject=new_claim.subject,
                    predicate=new_claim.predicate,
                    severity=sev,
                    description=(
                        f"Contradiction on {new_claim.subject} ({new_claim.predicate}): "
                        f"'{old.value}' [{old.doc_id}, {old.valid_from}] vs '{new_claim.value}' [{new_claim.doc_id}, {new_claim.valid_from}]."
                    ),
                    claim_a_id=old.id,
                    claim_b_id=new_claim.id,
                    claim_a=old,
                    claim_b=new_claim,
                    status="open",
                    detected_at=datetime.now(timezone.utc).isoformat(),
                )
                self.store.save_conflict(conflict)
                self._add_conflict_edge(old, new_claim)
                conflicts.append(conflict)

        # Also detect if an already-superseded claim is echoed later by a stale guide
        all_claims_again, _ = self.store.list_claims(None)
        superseded_matches = [
            c
            for c in all_claims_again
            if c.id != new_claim.id
            and c.subject.lower() == new_claim.subject.lower()
            and c.predicate.lower() == new_claim.predicate.lower()
            and c.status == "superseded"
            and not _values_conflict(c.value, new_claim.value)
            and new_claim.valid_from > c.valid_from
        ]
        if superseded_matches:
            newer_active = [
                c
                for c in all_claims_again
                if c.subject.lower() == new_claim.subject.lower()
                and c.predicate.lower() == new_claim.predicate.lower()
                and c.status == "active"
                and c.id != new_claim.id
            ]
            if newer_active:
                active_c = newer_active[0]
                conflict = ConflictRecord(
                    id=_make_id("CNF", f"{active_c.id}-{new_claim.id}"),
                    subject=new_claim.subject,
                    predicate=new_claim.predicate,
                    severity="high",
                    description=(
                        f"Outdated information detected: '{new_doc.title}' ({new_doc.timestamp}) still cites "
                        f"superseded '{new_claim.value}', whereas '{active_c.doc_title}' ({active_c.valid_from}) updated it to '{active_c.value}'."
                    ),
                    claim_a_id=active_c.id,
                    claim_b_id=new_claim.id,
                    claim_a=active_c,
                    claim_b=new_claim,
                    status="open",
                    detected_at=datetime.now(timezone.utc).isoformat(),
                )
                self.store.save_conflict(conflict)
                self._add_conflict_edge(active_c, new_claim)
                conflicts.append(conflict)

        return evolutions, conflicts

    def _add_conflict_edge(self, claim_a: ClaimRecord, claim_b: ClaimRecord) -> None:
        self.store.upsert_edge(
            GraphEdge(
                id=_make_id("E", f"conflict-{claim_a.doc_id}-{claim_b.doc_id}"),
                source=f"doc:{claim_a.doc_id}",
                target=f"doc:{claim_b.doc_id}",
                relation="CONFLICTS_WITH",
                doc_id=claim_b.doc_id,
                timestamp=claim_b.valid_from,
                properties={"subject": claim_a.subject, "predicate": claim_a.predicate},
            )
        )

    def _extract_decision(
        self,
        doc: DocumentRecord,
        entities: dict[str, list[str]],
        llm_data: dict[str, Any] | None,
    ) -> DecisionRecord | None:
        primary_project = entities["projects"][0]
        if llm_data and isinstance(llm_data.get("decision"), dict):
            d = llm_data["decision"]
            if d.get("title") and d.get("rationale"):
                alts = [
                    AlternativeOption(
                        option=str(a.get("option", "")),
                        reason_rejected=str(a.get("reason_rejected", "Not selected")),
                    )
                    for a in (d.get("alternatives") or [])
                    if isinstance(a, dict) and a.get("option")
                ]
                return DecisionRecord(
                    id=_make_id("DEC", f"{doc.id}-{d['title']}"),
                    title=str(d["title"]),
                    summary=str(d.get("summary", doc.summary)),
                    rationale=str(d["rationale"]),
                    alternatives=alts,
                    tradeoffs=str(d.get("tradeoffs", "")),
                    owner=doc.author,
                    approvers=[p for p in doc.participants if p != doc.author][:4],
                    project=str(d.get("project", primary_project)),
                    team=doc.team,
                    timestamp=doc.timestamp,
                    status="accepted",
                    source_doc_id=doc.id,
                    source_doc_title=doc.title,
                    sensitivity=doc.sensitivity,
                    impacted_entities=list(
                        dict.fromkeys([*(d.get("impacted_entities") or []), *entities["technologies"][:4]])
                    ),
                )

        lower = f"{doc.title}\n{doc.content}".lower()
        is_decision_doc = (
            doc.source_type == SourceType.RFC_ADR
            or any(
                marker in lower
                for marker in (
                    "decision:",
                    "we decided",
                    "agreed to",
                    "approved:",
                    "rationale:",
                    "alternatives considered",
                    "chose ",
                    "selected ",
                    "adr-",
                )
            )
        )
        if not is_decision_doc:
            return None

        # Extract rationale
        rationale_match = re.search(
            r"(?:Rationale|Reason|Why|Motivation|Because)\s*:\s*([^\n]+)",
            doc.content,
            flags=re.IGNORECASE,
        )
        if rationale_match:
            rationale = rationale_match.group(1).strip()
        else:
            because_sents = [
                s.strip()
                for s in re.split(r"(?<=[.!?])\s+", doc.content)
                if any(k in s.lower() for k in ("because", "due to", "to reduce", "to improve", "in order to", "eliminat", "prevent"))
            ]
            rationale = because_sents[0] if because_sents else doc.summary

        # Extract alternatives
        alternatives: list[AlternativeOption] = []
        alt_match = re.search(
            r"(?:Alternatives Considered|Rejected Options|Alternatives)\s*:\s*([^\n]+)",
            doc.content,
            flags=re.IGNORECASE,
        )
        if alt_match:
            raw_alts = re.split(r";|\|", alt_match.group(1))
            for chunk in raw_alts:
                chunk = chunk.strip()
                if not chunk:
                    continue
                if "(" in chunk and ")" in chunk:
                    opt, reason = chunk.split("(", 1)
                    alternatives.append(
                        AlternativeOption(option=opt.strip(" -"), reason_rejected=reason.rstrip("). "))
                    )
                elif "-" in chunk or ":" in chunk:
                    sep = ":" if ":" in chunk else "-"
                    opt, reason = chunk.split(sep, 1)
                    alternatives.append(AlternativeOption(option=opt.strip(), reason_rejected=reason.strip()))
                else:
                    alternatives.append(AlternativeOption(option=chunk, reason_rejected="Did not meet requirements"))
        else:
            # Pattern: "instead of X" or "over X"
            instead_match = re.search(
                r"(?:instead of|rather than|over)\s+([A-Za-z0-9\s/+-]{3,40}?)(?:,|\.|because)",
                doc.content,
                flags=re.IGNORECASE,
            )
            if instead_match:
                alternatives.append(
                    AlternativeOption(
                        option=instead_match.group(1).strip(),
                        reason_rejected="Outperformed on reliability, scale, or cost criteria",
                    )
                )

        tradeoff_match = re.search(r"(?:Trade-?offs?|Risk|Downside)\s*:\s*([^\n]+)", doc.content, flags=re.IGNORECASE)
        tradeoffs = tradeoff_match.group(1).strip() if tradeoff_match else ""

        decision_title = doc.title
        title_match = re.search(r"Decision\s*:\s*([^\n.]+)", doc.content, flags=re.IGNORECASE)
        if title_match:
            decision_title = title_match.group(1).strip()

        return DecisionRecord(
            id=_make_id("DEC", f"{doc.id}-{decision_title}"),
            title=decision_title,
            summary=doc.summary,
            rationale=rationale,
            alternatives=alternatives,
            tradeoffs=tradeoffs,
            owner=doc.author,
            approvers=[p for p in doc.participants if p != doc.author][:4],
            project=primary_project,
            team=doc.team,
            timestamp=doc.timestamp,
            status="accepted",
            source_doc_id=doc.id,
            source_doc_title=doc.title,
            sensitivity=doc.sensitivity,
            impacted_entities=[*entities["projects"], *entities["technologies"][:4]],
        )

    def _reconcile_decision(self, new_dec: DecisionRecord) -> None:
        existing, _ = self.store.list_decisions(None)
        new_tokens = set(re.findall(r"[a-z0-9]+", new_dec.title.lower()))
        for old in existing:
            if old.id == new_dec.id or old.status == "superseded":
                continue
            if old.project.lower() != new_dec.project.lower():
                continue
            old_tokens = set(re.findall(r"[a-z0-9]+", old.title.lower()))
            overlap = len(new_tokens & old_tokens) / max(1, len(new_tokens | old_tokens))
            if overlap >= 0.25 and new_dec.timestamp >= old.timestamp:
                lower_summary = f"{new_dec.title} {new_dec.summary}".lower()
                if any(v in lower_summary for v in EVOLUTION_VERBS) or "v2" in lower_summary or "v3" in lower_summary:
                    self.store.update_decision_status(old.id, status="superseded", superseded_by=new_dec.id)

    def _link_decision_to_graph(self, dec: DecisionRecord) -> None:
        dec_node_id = f"decision:{dec.id}"
        self.store.upsert_node(
            GraphNode(
                id=dec_node_id,
                label=dec.title[:40],
                node_type="decision",
                properties={
                    "decision_id": dec.id,
                    "doc_id": dec.source_doc_id,
                    "status": dec.status,
                    "timestamp": dec.timestamp,
                    "project": dec.project,
                },
            )
        )
        self.store.upsert_edge(
            GraphEdge(
                id=_make_id("E", f"doc-{dec.source_doc_id}-dec-{dec.id}"),
                source=f"doc:{dec.source_doc_id}",
                target=dec_node_id,
                relation="RECORDS_DECISION",
                doc_id=dec.source_doc_id,
                timestamp=dec.timestamp,
            )
        )
        self.store.upsert_edge(
            GraphEdge(
                id=_make_id("E", f"person-{dec.owner}-dec-{dec.id}"),
                source=f"person:{_slug(dec.owner)}",
                target=dec_node_id,
                relation="MADE_DECISION",
                doc_id=dec.source_doc_id,
                timestamp=dec.timestamp,
            )
        )
        self.store.upsert_edge(
            GraphEdge(
                id=_make_id("E", f"dec-{dec.id}-proj-{dec.project}"),
                source=dec_node_id,
                target=f"project:{_slug(dec.project)}",
                relation="GOVERNS_PROJECT",
                doc_id=dec.source_doc_id,
                timestamp=dec.timestamp,
            )
        )

    def resolve_conflict(self, conflict_id: str, resolution: str, note: str = "") -> ConflictRecord | None:
        conflicts, _ = self.store.list_conflicts(None)
        target = next((c for c in conflicts if c.id == conflict_id), None)
        if not target:
            return None

        ca, cb = target.claim_a, target.claim_b
        if resolution == "contextual":
            return self.store.resolve_conflict(
                conflict_id,
                status="resolved_contextual",
                note=note or "Marked as valid in separate contexts/environments.",
            )

        older_claim = ca
        newer_claim = cb
        if resolution == "supersede_a":
            older_claim, newer_claim = ca, cb
        elif resolution == "supersede_b":
            older_claim, newer_claim = cb, ca
        elif ca and cb and cb.valid_from < ca.valid_from:
            older_claim, newer_claim = cb, ca

        if older_claim and newer_claim:
            self.store.update_claim_status(
                older_claim.id,
                status="superseded",
                valid_to=newer_claim.valid_from,
                superseded_by=newer_claim.id,
            )
            self.store.upsert_edge(
                GraphEdge(
                    id=_make_id("E", f"resolved-supersedes-{newer_claim.doc_id}-{older_claim.doc_id}"),
                    source=f"doc:{newer_claim.doc_id}",
                    target=f"doc:{older_claim.doc_id}",
                    relation="SUPERSEDES",
                    doc_id=newer_claim.doc_id,
                    timestamp=newer_claim.valid_from,
                )
            )
        return self.store.resolve_conflict(
            conflict_id,
            status="resolved_superseded",
            note=note or f"Superseded older claim from {older_claim.doc_id if older_claim else 'prior record'}.",
        )

    # --- Proactive Knowledge Discovery ---
    def discover_insights(self, role: UserRole) -> list[DiscoveryInsight]:
        docs, _ = self.store.list_documents(role)
        decisions, _ = self.store.list_decisions(role)
        conflicts, _ = self.store.list_conflicts(role)
        claims, _ = self.store.list_claims(role)

        insights: list[DiscoveryInsight] = []

        # 1. Cross-team overlapping initiatives (hidden duplicate work)
        overlap_topics = {
            "rate limiting & edge caching": ("rate limit", "cache", "throttl", "quota", "caching"),
            "token & identity verification": ("jwt", "token", "rs256", "auth", "sso"),
            "observability & latency tracing": ("opentelemetry", "tracing", "telemetry", "latency"),
        }
        for topic_name, keywords in overlap_topics.items():
            matching_by_team: dict[str, list[DocumentRecord]] = defaultdict(list)
            for d in docs:
                text_l = f"{d.title} {d.content}".lower()
                if any(kw in text_l for kw in keywords):
                    matching_by_team[d.team].append(d)
            teams = [t for t in matching_by_team if t != "All"]
            if len(teams) >= 2:
                involved_docs = [d for t in teams for d in matching_by_team[t]]
                insights.append(
                    DiscoveryInsight(
                        id=_make_id("INS", f"overlap-{topic_name}"),
                        category="overlap",
                        severity="medium",
                        title=f"Cross-Team Overlap: {topic_name.title()}",
                        description=(
                            f"{len(teams)} teams ({', '.join(sorted(teams))}) are independently building or specifying "
                            f"solutions around {topic_name} across {len(involved_docs)} documents."
                        ),
                        recommendation=(
                            f"Convene a quick sync between {', '.join(sorted(teams))} owners to share one reusable component "
                            f"instead of maintaining parallel implementations."
                        ),
                        related_entities=sorted(teams),
                        related_doc_ids=[d.id for d in involved_docs[:4]],
                    )
                )

        # 1b. Dynamic TF-IDF cosine similarity overlap across teams (discovers novel overlaps beyond presets)
        stop = {"this", "that", "with", "from", "have", "will", "been", "were", "team", "project", "document", "using", "across", "into", "their", "they", "which", "about", "more", "than", "also"}
        doc_vecs: list[tuple[DocumentRecord, dict[str, float]]] = []
        for d in docs:
            if d.team == "All":
                continue
            toks = [t for t in re.findall(r"[a-z0-9]{4,}", f"{d.title} {d.content}".lower()) if t not in stop]
            if not toks:
                continue
            counts: dict[str, float] = defaultdict(float)
            for t in toks:
                counts[t] += 1.0
            norm = sum(v * v for v in counts.values()) ** 0.5 or 1.0
            doc_vecs.append((d, {k: v / norm for k, v in counts.items()}))

        existing_doc_pairs = {tuple(sorted(ins.related_doc_ids[:2])) for ins in insights if ins.category == "overlap"}
        for i in range(len(doc_vecs)):
            d1, v1 = doc_vecs[i]
            for j in range(i + 1, len(doc_vecs)):
                d2, v2 = doc_vecs[j]
                if d1.team == d2.team:
                    continue
                pair_key = tuple(sorted((d1.id, d2.id)))
                if pair_key in existing_doc_pairs:
                    continue
                shared = set(v1.keys()) & set(v2.keys())
                if len(shared) < 3:
                    continue
                sim = sum(v1[k] * v2[k] for k in shared)
                if sim >= 0.22:
                    top_terms = sorted(shared, key=lambda k: v1[k] * v2[k], reverse=True)[:4]
                    insights.append(
                        DiscoveryInsight(
                            id=_make_id("INS", f"dyn-overlap-{pair_key[0]}-{pair_key[1]}"),
                            category="overlap",
                            severity="medium",
                            title=f"Semantic Cross-Team Overlap ({d1.team} ↔ {d2.team})",
                            description=(
                                f"'{d1.title}' ({d1.team}) and '{d2.title}' ({d2.team}) share strong semantic overlap "
                                f"(similarity {sim:.2f}) around: {', '.join(top_terms)}."
                            ),
                            recommendation=f"Connect {d1.author} ({d1.team}) and {d2.author} ({d2.team}) to align on shared design.",
                            related_entities=[d1.team, d2.team, *top_terms[:2]],
                            related_doc_ids=[d1.id, d2.id],
                        )
                    )
                    existing_doc_pairs.add(pair_key)

        # 2. Stale / contradicted reference docs
        open_conflicts = [c for c in conflicts if c.status == "open"]
        if open_conflicts:
            doc_ids: list[str] = []
            subjects: list[str] = []
            for c in open_conflicts:
                subjects.append(c.subject)
                if c.claim_b and c.claim_b.doc_id not in doc_ids:
                    doc_ids.append(c.claim_b.doc_id)
                if c.claim_a and c.claim_a.doc_id not in doc_ids:
                    doc_ids.append(c.claim_a.doc_id)
            insights.append(
                DiscoveryInsight(
                    id=_make_id("INS", f"stale-{len(open_conflicts)}"),
                    category="stale_doc",
                    severity="high",
                    title=f"{len(open_conflicts)} Active Knowledge Contradiction(s) Need Alignment",
                    description=(
                        f"Conflicting claims were detected across {', '.join(dict.fromkeys(subjects))}. "
                        f"Outdated onboarding/marketing docs can mislead teammates and new hires."
                    ),
                    recommendation="Review the Conflict Detector tab to supersede outdated claims and notify document owners.",
                    related_entities=list(dict.fromkeys(subjects)),
                    related_doc_ids=doc_ids[:5],
                )
            )

        # 3. Single Point of Failure (Bus Factor = 1 on key projects/decisions)
        owner_decisions: dict[str, list[DecisionRecord]] = defaultdict(list)
        for dec in decisions:
            if dec.status == "accepted" and not dec.approvers:
                owner_decisions[dec.owner].append(dec)
        for owner, decs in owner_decisions.items():
            if len(decs) >= 1:
                insights.append(
                    DiscoveryInsight(
                        id=_make_id("INS", f"busfactor-{owner}"),
                        category="bus_factor",
                        severity="medium",
                        title=f"Single-Owner Decision Concentration: {owner}",
                        description=(
                            f"{owner} is the sole recorded decision-maker without listed peer approvers on "
                            f"{len(decs)} active decision(s): {', '.join(d.title for d in decs[:2])}."
                        ),
                        recommendation=f"Assign a secondary architectural reviewer from {decs[0].team} to preserve institutional continuity.",
                        related_entities=[owner, *[d.project for d in decs[:2]]],
                        related_doc_ids=[d.source_doc_id for d in decs[:3]],
                    )
                )

        # 4. Cross-team dependency risk (Decision impacts project/tech used by another team)
        proj_teams: dict[str, set[str]] = defaultdict(set)
        for d in docs:
            for p in KNOWN_PROJECTS:
                if p.lower() in f"{d.title} {d.content}".lower() and d.team != "All":
                    proj_teams[p].add(d.team)
        for dec in decisions:
            if dec.status != "accepted":
                continue
            teams_on_proj = proj_teams.get(dec.project, set()) - {dec.team}
            if teams_on_proj:
                # Check if any participant was from the impacted team
                src_doc = self.store.get_document(dec.source_doc_id)
                participants_str = " ".join(src_doc.participants) if src_doc else ""
                if len(dec.approvers) <= 1 and not any(t.lower() in participants_str.lower() for t in teams_on_proj):
                    insights.append(
                        DiscoveryInsight(
                            id=_make_id("INS", f"xteam-{dec.id}"),
                            category="cross_team_risk",
                            severity="low",
                            title=f"Cross-Team Ripple Effect on {dec.project}",
                            description=(
                                f"{dec.team} decision '{dec.title}' ({dec.timestamp}) affects {dec.project}, "
                                f"which also involves {', '.join(sorted(teams_on_proj))}."
                            ),
                            recommendation=f"Ensure {', '.join(sorted(teams_on_proj))} leads are subscribed to {dec.project} decision updates.",
                            related_entities=[dec.project, dec.team, *sorted(teams_on_proj)],
                            related_doc_ids=[dec.source_doc_id],
                        )
                    )

        # 5. Knowledge bridge (active claim evolution summary)
        superseded_claims = [c for c in claims if c.status == "superseded"]
        if superseded_claims:
            subjects_evolved = list(dict.fromkeys(c.subject for c in superseded_claims))
            insights.append(
                DiscoveryInsight(
                    id=_make_id("INS", "evolution-summary"),
                    category="knowledge_bridge",
                    severity="low",
                    title=f"Institutional Evolution Tracked Across {len(subjects_evolved)} Core System(s)",
                    description=(
                        f"{len(superseded_claims)} historical claim(s) for {', '.join(subjects_evolved[:3])} have been preserved "
                        f"with supersession chains so teams never repeat rejected paths."
                    ),
                    recommendation="Use the Memory Evolution timeline during sprint planning or onboarding.",
                    related_entities=subjects_evolved[:4],
                    related_doc_ids=list(dict.fromkeys(c.doc_id for c in superseded_claims[:4])),
                )
            )

        return insights[:8]

    def _extract_action_items(
        self,
        doc: DocumentRecord,
        entities: dict[str, list[str]],
        llm_data: dict[str, Any] | None,
    ) -> list[ActionItemRecord]:
        items: list[ActionItemRecord] = []
        primary_project = entities["projects"][0]

        if llm_data and isinstance(llm_data.get("action_items"), list):
            for idx, raw in enumerate(llm_data["action_items"][:5]):
                if not isinstance(raw, dict):
                    continue
                task_txt = str(raw.get("task", "")).strip()
                if len(task_txt) < 5:
                    continue
                prio = str(raw.get("priority", "medium")).lower()
                if prio not in ("high", "medium", "low"):
                    prio = "medium"
                items.append(
                    ActionItemRecord(
                        id=_make_id("ACT", f"{doc.id}-{idx}-{task_txt}"),
                        task=task_txt,
                        owner=str(raw.get("owner") or doc.author).strip(),
                        team=doc.team,
                        priority=prio,  # type: ignore[arg-type]
                        status="open",
                        due_date=str(raw.get("due_date", "") or "").strip(),
                        project=primary_project,
                        source_doc_id=doc.id,
                        source_doc_title=doc.title,
                        timestamp=doc.timestamp,
                        sensitivity=doc.sensitivity,
                    )
                )
            if items:
                return items

        # Deterministic extraction of action items / follow-ups
        action_patterns = [
            r"^(?:Action(?:\s*Item)?|TODO|Follow-?up|Next\s*Step|Mandate)\s*:\s*(.+)$",
            r"\b(?:Please\s+align|Requires\s+dual-write|Mandate\s+two-person|Started\s+building)\b[^.\n]+",
        ]
        found_lines: list[str] = []
        for pat in action_patterns:
            for match in re.finditer(pat, doc.content, flags=re.IGNORECASE | re.MULTILINE):
                line = match.group(1) if match.lastindex else match.group(0)
                clean = line.strip().rstrip(".")
                if len(clean) >= 12 and clean not in found_lines:
                    found_lines.append(clean)

        # Also catch bulleted "- [ ] ..." tasks
        for match in re.finditer(r"^\s*[-*]\s*\[\s*\]\s*(.+)$", doc.content, flags=re.MULTILINE):
            clean = match.group(1).strip()
            if len(clean) >= 6 and clean not in found_lines:
                found_lines.append(clean)

        for idx, task_txt in enumerate(found_lines[:4]):
            low = task_txt.lower()
            prio = "high" if any(k in low for k in ("security", "soc2", "mandate", "urgent", "blocker", "two-person", "audit")) else "medium"
            due_m = re.search(r"(?:by|due|before)\s+([A-Z][a-z]+\s+\d{1,2}(?:,\s*\d{4})?|\d{4}-\d{2}-\d{2})", task_txt, flags=re.IGNORECASE)
            items.append(
                ActionItemRecord(
                    id=_make_id("ACT", f"{doc.id}-{idx}-{task_txt}"),
                    task=task_txt,
                    owner=doc.author,
                    team=doc.team,
                    priority=prio,  # type: ignore[arg-type]
                    status="open",
                    due_date=due_m.group(1) if due_m else "",
                    project=primary_project,
                    source_doc_id=doc.id,
                    source_doc_title=doc.title,
                    timestamp=doc.timestamp,
                    sensitivity=doc.sensitivity,
                )
            )
        return items

    def generate_briefing(self, role: UserRole) -> BriefingResponse:
        profile = ROLE_PROFILES[role]
        docs, redacted_docs = self.store.list_documents(role)
        actions, _ = self.store.list_action_items(role)
        conflicts, _ = self.store.list_conflicts(role)
        decisions, _ = self.store.list_decisions(role)
        discoveries = self.discover_insights(role)

        open_actions = [a for a in actions if a.status == "open"]
        # Prioritize current user's team actions first
        open_actions.sort(
            key=lambda a: (
                0 if a.team.lower() == profile.team.lower() else 1,
                0 if a.priority == "high" else (1 if a.priority == "medium" else 2),
                a.timestamp,
            )
        )
        open_conflicts = [c for c in conflicts if c.status == "open"]

        briefing_md, engine_used = self.llm.synthesize_briefing(
            role_profile=profile,
            recent_docs=docs[:6],
            open_actions=open_actions,
            open_conflicts=open_conflicts,
            decisions=decisions[:4],
            discoveries=discoveries,
        )
        self.store.log_audit(
            role=role,
            action="briefing",
            detail=f"Generated productivity briefing via {engine_used}",
            redacted_count=redacted_docs,
        )
        return BriefingResponse(
            role=profile,
            engine_used=engine_used,
            briefing_markdown=briefing_md,
            open_actions=open_actions[:12],
            open_conflicts_count=len(open_conflicts),
            top_decisions=decisions[:4],
            redacted_count=redacted_docs,
        )

    def compute_memory_health(self, role: UserRole) -> dict[str, Any]:
        """Compute an Institutional Memory Health Score (0-100) for the authorized scope."""
        decisions, _ = self.store.list_decisions(role)
        conflicts, _ = self.store.list_conflicts(role)
        actions, _ = self.store.list_action_items(role)
        claims, _ = self.store.list_claims(role)

        total_confs = max(1, len(conflicts))
        open_confs = sum(1 for c in conflicts if c.status == "open")
        conflict_score = max(0, round(100 * (1 - open_confs / (total_confs + 1))))

        accepted_decs = [d for d in decisions if d.status == "accepted"]
        reviewed_decs = sum(1 for d in accepted_decs if len(d.approvers) >= 1)
        review_score = round(100 * reviewed_decs / max(1, len(accepted_decs))) if accepted_decs else 80

        if actions:
            done_actions = sum(1 for a in actions if a.status == "done")
            action_score = round(40 + 60 * (done_actions / len(actions)))
        else:
            action_score = 75

        active_claims = sum(1 for c in claims if c.status == "active")
        continuity_score = min(100, 60 + active_claims * 3)

        overall = round(
            conflict_score * 0.40 + review_score * 0.25 + action_score * 0.20 + continuity_score * 0.15
        )
        grade = "A" if overall >= 85 else ("B" if overall >= 70 else ("C" if overall >= 55 else "D"))
        return {
            "score": overall,
            "grade": grade,
            "breakdown": {
                "conflict_hygiene": conflict_score,
                "decision_review": review_score,
                "action_execution": action_score,
                "knowledge_continuity": continuity_score,
            },
        }

    def export_memory_report(self, role: UserRole) -> str:
        """Generate a clean RBAC-filtered Markdown Organizational Memory Report."""
        profile = ROLE_PROFILES[role]
        docs, redacted = self.store.list_documents(role)
        decisions, _ = self.store.list_decisions(role)
        conflicts, _ = self.store.list_conflicts(role)
        actions, _ = self.store.list_action_items(role)
        discoveries = self.discover_insights(role)
        health = self.compute_memory_health(role)

        lines = [
            f"# TRACE — Organizational Memory Report",
            f"- **Role Scope:** {profile.label} (`{profile.role.value}`)",
            f"- **Memory Health Score:** {health['score']}% (Grade {health['grade']})",
            f"- **Authorized Records:** {len(docs)} (Withheld by RBAC: {redacted})",
            "",
            "## Key Decisions",
        ]
        for d in decisions:
            lines.append(f"- **[{d.status.upper()}] {d.title}** (`{d.source_doc_id}`, {d.timestamp}, Owner: {d.owner}): {d.rationale}")
        lines.append("\n## Open Contradictions & Stale Knowledge")
        open_confs = [c for c in conflicts if c.status == "open"]
        if open_confs:
            for c in open_confs:
                lines.append(f"- **[{c.severity.upper()}] {c.subject} ({c.predicate})**: {c.description}")
        else:
            lines.append("- No open conflicts.")
        lines.append("\n## Action Items")
        for a in actions:
            mark = "x" if a.status == "done" else " "
            lines.append(f"- [{mark}] **[{a.priority.upper()}]** {a.task} (Owner: {a.owner}, Source: {a.source_doc_id})")
        lines.append("\n## Proactive Discoveries")
        for ins in discoveries:
            lines.append(f"- **{ins.title}** ({ins.severity}): {ins.recommendation}")
        return "\n".join(lines)

    def rediscover_forgotten_solution(
        self,
        issue: str,
        current_project: str,
        role: UserRole,
        retriever: Any,
    ) -> dict[str, Any]:
        """Slide 05 Innovation: 5-step Forgotten Knowledge Discovery across unrelated historical projects."""
        import time

        t0 = time.perf_counter()
        docs, redacted = self.store.list_documents(role)
        issue_tokens = {t for t in re.findall(r"[a-z0-9]{3,}", issue.lower())}

        # Prefer older reports/ADRs from unrelated projects solving a similar issue
        scored_matches: list[tuple[float, DocumentRecord]] = []
        for d in docs:
            text_l = f"{d.title} {d.content} {' '.join(d.tags)}".lower()
            doc_tokens = set(re.findall(r"[a-z0-9]{3,}", text_l))
            overlap = len(issue_tokens & doc_tokens)
            if overlap == 0:
                continue
            score = float(overlap) * 1.5
            # Boost reports / historical fixes from OTHER projects
            if current_project.lower() not in text_l:
                score += 1.6
            if d.timestamp <= "2026-08-31":
                score += 1.4
            if "historical" in text_l or "solution implemented" in text_l or "outcome:" in text_l:
                score += 1.8
            scored_matches.append((score, d))

        scored_matches.sort(key=lambda pair: (pair[0], -int(pair[1].timestamp.replace("-", "")[:8] or "0")), reverse=True)
        top_history = scored_matches[:3]

        # Extract connected projects from matched documents
        connected_projects: list[str] = [current_project]
        for _, d in top_history:
            for p in KNOWN_PROJECTS:
                if p.lower() in f"{d.title} {d.content}".lower() and p not in connected_projects:
                    connected_projects.append(p)

        # Also query retriever for grounded synthesis
        q_resp = retriever.query(
            question=f"Historical solution for {current_project} issue: {issue}",
            role=role,
            include_superseded=True,
        )

        if top_history:
            lead_score, lead_doc = top_history[0]
            sol_match = re.search(r"(?:Solution Implemented|Decision|Outcome)\s*:\s*([^\n]+)", lead_doc.content, flags=re.IGNORECASE)
            recommended = sol_match.group(1).strip() if sol_match else lead_doc.summary
            explanation = (
                f"Rediscovered **{lead_doc.title}** (`{lead_doc.id}`, dated `{lead_doc.timestamp}`, authored by *{lead_doc.author}*). "
                f"Even though it occurred in an unrelated project, its root pattern directly matches your current issue."
            )
        else:
            recommended = "No prior historical solution matched closely; consider logging an ADR once resolved."
            explanation = "No matching historical records were found within your authorized clearance."

        elapsed_ms = max(1, round((time.perf_counter() - t0) * 1000))
        return {
            "current_issue": issue,
            "current_project": current_project,
            "similar_history": [
                {
                    "doc_id": d.id,
                    "title": d.title,
                    "timestamp": d.timestamp,
                    "author": d.author,
                    "team": d.team,
                    "source_type": d.source_type.value,
                    "match_score": round(sc, 2),
                    "summary": d.summary or d.content[:220],
                }
                for sc, d in top_history
            ],
            "connected_projects": connected_projects,
            "explanation_with_citations": explanation,
            "recommended_solution": recommended,
            "ai_synthesis": q_resp.answer,
            "engine_used": q_resp.engine_used,
            "response_time_ms": elapsed_ms,
            "redacted_count": redacted,
        }

    def compute_knowledge_analytics(self, role: UserRole) -> dict[str, Any]:
        """Slide 04 #07: Reveal organizational knowledge trends, channel distribution, and information gaps."""
        docs, redacted = self.store.list_documents(role)
        decisions, _ = self.store.list_decisions(role)
        conflicts, _ = self.store.list_conflicts(role)
        claims, _ = self.store.list_claims(role)
        actions, _ = self.store.list_action_items(role)

        by_source: dict[str, int] = defaultdict(int)
        by_team: dict[str, int] = defaultdict(int)
        by_month: dict[str, int] = defaultdict(int)
        for d in docs:
            by_source[d.source_type.value] += 1
            by_team[d.team] += 1
            by_month[d.timestamp[:7]] += 1

        # Identify Information Gaps
        gaps: list[dict[str, str]] = []
        decided_projects = {d.project for d in decisions}
        for proj in KNOWN_PROJECTS:
            mentioned = any(proj.lower() in f"{d.title} {d.content}".lower() for d in docs)
            if mentioned and proj not in decided_projects:
                gaps.append(
                    {
                        "type": "Missing Decision Record",
                        "entity": proj,
                        "detail": f"{proj} is referenced in documents/discussions but has no formal Decision Record (ADR) capturing rationale.",
                    }
                )
        for dec in decisions:
            if dec.status == "accepted" and not dec.approvers:
                gaps.append(
                    {
                        "type": "Single-Owner Bus Factor",
                        "entity": dec.project,
                        "detail": f"'{dec.title}' ({dec.source_doc_id}) has 0 peer approvers beyond {dec.owner}.",
                    }
                )
        open_confs = [c for c in conflicts if c.status == "open"]
        if open_confs:
            gaps.append(
                {
                    "type": "Unresolved Contradictions",
                    "entity": f"{len(open_confs)} Topic(s)",
                    "detail": f"{len(open_confs)} active conflicts risk misleading teams or onboarding hires.",
                }
            )

        return {
            "totals": {
                "documents": len(docs),
                "redacted": redacted,
                "decisions": len(decisions),
                "claims": len(claims),
                "open_conflicts": len(open_confs),
                "open_actions": sum(1 for a in actions if a.status == "open"),
            },
            "by_source": dict(sorted(by_source.items())),
            "by_team": dict(sorted(by_team.items())),
            "monthly_trend": [{"month": m, "count": cnt} for m, cnt in sorted(by_month.items())],
            "information_gaps": gaps[:8],
            "memory_health": self.compute_memory_health(role),
        }

    def run_evaluation_suite(self, retriever: Any, role: UserRole) -> dict[str, Any]:
        """Slide 06 Evaluation: Check correctness, relevance, citations, and response time."""
        benchmarks = [
            {
                "question": "Why did Sentinel IAM move away from Redis session cookies?",
                "expected_doc": "DOC-004",
            },
            {
                "question": "Why did Pulse Analytics migrate to ClickHouse?",
                "expected_doc": "DOC-005",
            },
            {
                "question": "What is Project Atlas revised launch date?",
                "expected_doc": "DOC-009",
            },
            {
                "question": "How did Customer Portal fix webhook retry storms and database pool exhaustion?",
                "expected_doc": "DOC-013",
            },
            {
                "question": "How did NovaPay Checkout prevent duplicate charges during burst traffic?",
                "expected_doc": "DOC-014",
            },
        ]
        results: list[dict[str, Any]] = []
        for bm in benchmarks:
            q_res = retriever.query(bm["question"], role=role, include_superseded=True)
            cited_ids = [c.doc_id for c in q_res.citations]
            hit = bm["expected_doc"] in cited_ids
            ev = q_res.evaluation or {}
            results.append(
                {
                    "question": bm["question"],
                    "expected_doc": bm["expected_doc"],
                    "top_cited": cited_ids[:3],
                    "passed": hit,
                    "response_time_ms": ev.get("response_time_ms", 1),
                    "relevance_score": ev.get("relevance_score", 0),
                    "groundedness_score": ev.get("groundedness_score", 0),
                }
            )
        passed_count = sum(1 for r in results if r["passed"])
        avg_ms = round(sum(r["response_time_ms"] for r in results) / max(1, len(results)), 1)
        avg_rel = round(sum(r["relevance_score"] for r in results) / max(1, len(results)), 1)
        avg_grd = round(sum(r["groundedness_score"] for r in results) / max(1, len(results)), 1)
        return {
            "role": role.value,
            "summary": {
                "total_cases": len(results),
                "passed_cases": passed_count,
                "pass_rate_pct": round(100 * passed_count / max(1, len(results))),
                "avg_response_time_ms": avg_ms,
                "avg_relevance_pct": avg_rel,
                "avg_groundedness_pct": avg_grd,
            },
            "cases": results,
        }
