"""SQLite persistence layer for Project Echo organizational memory."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import (
    ActionItemRecord,
    AlternativeOption,
    ClaimRecord,
    ConflictRecord,
    DecisionRecord,
    DocumentRecord,
    GraphEdge,
    GraphNode,
    ROLE_PROFILES,
    SensitivityLevel,
    SourceType,
    UserRole,
)


def can_role_access(role: UserRole, doc_team: str, sensitivity: SensitivityLevel) -> bool:
    """Enforce role-based access control (RBAC) across organizational sensitivity tiers."""
    profile = ROLE_PROFILES[role]
    if sensitivity not in profile.clearance:
        return False
    if sensitivity in (SensitivityLevel.PUBLIC, SensitivityLevel.INTERNAL):
        return True
    if role in (UserRole.EXECUTIVE, UserRole.SECURITY_OFFICER):
        return True
    if sensitivity == SensitivityLevel.TEAM_RESTRICTED:
        return doc_team.lower() in (profile.team.lower(), "all", "shared")
    return False


class MemoryStore:
    """Thread-safe SQLite store for documents, knowledge graph, claims, decisions, conflicts, and audit logs."""

    def __init__(self, db_path: str | Path = "echo_memory.db") -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    source_type TEXT NOT NULL,
                    author TEXT NOT NULL,
                    participants_json TEXT NOT NULL DEFAULT '[]',
                    team TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    sensitivity TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS nodes (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    node_type TEXT NOT NULL,
                    properties_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS edges (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    target TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    weight REAL NOT NULL DEFAULT 1.0,
                    doc_id TEXT,
                    timestamp TEXT,
                    properties_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS claims (
                    id TEXT PRIMARY KEY,
                    subject TEXT NOT NULL,
                    predicate TEXT NOT NULL,
                    value TEXT NOT NULL,
                    statement TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    valid_from TEXT NOT NULL,
                    valid_to TEXT,
                    superseded_by TEXT,
                    doc_id TEXT NOT NULL,
                    doc_title TEXT NOT NULL,
                    author TEXT NOT NULL,
                    team TEXT NOT NULL,
                    sensitivity TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.85
                );

                CREATE TABLE IF NOT EXISTS decisions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    alternatives_json TEXT NOT NULL DEFAULT '[]',
                    tradeoffs TEXT NOT NULL DEFAULT '',
                    owner TEXT NOT NULL,
                    approvers_json TEXT NOT NULL DEFAULT '[]',
                    project TEXT NOT NULL,
                    team TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'accepted',
                    superseded_by TEXT,
                    source_doc_id TEXT NOT NULL,
                    source_doc_title TEXT NOT NULL,
                    sensitivity TEXT NOT NULL,
                    impacted_entities_json TEXT NOT NULL DEFAULT '[]'
                );

                CREATE TABLE IF NOT EXISTS conflicts (
                    id TEXT PRIMARY KEY,
                    subject TEXT NOT NULL,
                    predicate TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    description TEXT NOT NULL,
                    claim_a_id TEXT NOT NULL,
                    claim_b_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    resolution_note TEXT,
                    detected_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    role TEXT NOT NULL,
                    action TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    redacted_count INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS action_items (
                    id TEXT PRIMARY KEY,
                    task TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    team TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'medium',
                    status TEXT NOT NULL DEFAULT 'open',
                    due_date TEXT NOT NULL DEFAULT '',
                    project TEXT NOT NULL DEFAULT '',
                    source_doc_id TEXT NOT NULL,
                    source_doc_title TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    sensitivity TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chat_conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    role TEXT NOT NULL,
                    last_response_id TEXT,
                    model TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    content TEXT NOT NULL,
                    response_id TEXT,
                    model TEXT NOT NULL DEFAULT '',
                    citations_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS library_documents (
                    id TEXT PRIMARY KEY,
                    original_filename TEXT NOT NULL,
                    display_title TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    sha256_hash TEXT NOT NULL,
                    upload_date TEXT NOT NULL,
                    last_modified TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    visibility TEXT NOT NULL DEFAULT 'private',
                    category TEXT NOT NULL DEFAULT 'Other',
                    description TEXT NOT NULL DEFAULT '',
                    processing_status TEXT NOT NULL DEFAULT 'uploaded',
                    extraction_status TEXT NOT NULL DEFAULT 'pending',
                    indexing_status TEXT NOT NULL DEFAULT 'pending',
                    error_message TEXT NOT NULL DEFAULT '',
                    ocr_required INTEGER NOT NULL DEFAULT 0,
                    storage_key TEXT NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    word_count INTEGER NOT NULL DEFAULT 0,
                    preview_text TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_lib_docs_owner ON library_documents(owner_id);
                CREATE INDEX IF NOT EXISTS idx_lib_docs_hash ON library_documents(owner_id, sha256_hash);
                CREATE INDEX IF NOT EXISTS idx_lib_docs_cat ON library_documents(category);
                CREATE INDEX IF NOT EXISTS idx_lib_docs_status ON library_documents(processing_status);

                CREATE TABLE IF NOT EXISTS document_categories (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    is_default INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    UNIQUE(name, owner_id)
                );

                CREATE TABLE IF NOT EXISTS document_tags (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    tag TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_doc_tags_doc ON document_tags(document_id);
                CREATE INDEX IF NOT EXISTS idx_doc_tags_tag ON document_tags(tag);

                CREATE TABLE IF NOT EXISTS document_chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    page_number INTEGER,
                    section_label TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    token_count INTEGER NOT NULL DEFAULT 0,
                    tf_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_doc_chunks_doc ON document_chunks(document_id);

                CREATE TABLE IF NOT EXISTS document_processing_jobs (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress_pct INTEGER NOT NULL DEFAULT 0,
                    detail TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_doc_jobs_doc ON document_processing_jobs(document_id);

                CREATE TABLE IF NOT EXISTS document_access_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    allowed INTEGER NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    timestamp TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_doc_access_doc ON document_access_records(document_id);
                """
            )
            now = datetime.now(timezone.utc).isoformat()
            for default_cat in ("Personal", "Education", "Work", "Projects", "Research", "Finance", "Other"):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO document_categories (id, name, owner_id, is_default, created_at)
                    VALUES (?, ?, '__global__', 1, ?)
                    """,
                    (f"CAT-{default_cat.upper()}", default_cat, now),
                )

    def clear_all(self) -> None:
        with self._conn() as conn:
            for table in ("documents", "nodes", "edges", "claims", "decisions", "conflicts", "audit_logs", "action_items"):
                conn.execute(f"DELETE FROM {table}")

    def document_count(self) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM documents").fetchone()
            return int(row["cnt"]) if row else 0

    # --- Documents ---
    def save_document(self, doc: DocumentRecord) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO documents
                (id, title, content, summary, source_type, author, participants_json, team, timestamp, sensitivity, tags_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc.id,
                    doc.title,
                    doc.content,
                    doc.summary,
                    doc.source_type.value,
                    doc.author,
                    json.dumps(doc.participants),
                    doc.team,
                    doc.timestamp,
                    doc.sensitivity.value,
                    json.dumps(doc.tags),
                    doc.created_at or datetime.now(timezone.utc).isoformat(),
                ),
            )

    def _row_to_doc(self, row: sqlite3.Row) -> DocumentRecord:
        return DocumentRecord(
            id=row["id"],
            title=row["title"],
            content=row["content"],
            summary=row["summary"],
            source_type=SourceType(row["source_type"]),
            author=row["author"],
            participants=json.loads(row["participants_json"]),
            team=row["team"],
            timestamp=row["timestamp"],
            sensitivity=SensitivityLevel(row["sensitivity"]),
            tags=json.loads(row["tags_json"]),
            created_at=row["created_at"],
        )

    def list_documents(self, role: UserRole | None = None) -> tuple[list[DocumentRecord], int]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM documents ORDER BY timestamp DESC, id DESC").fetchall()
        docs = [self._row_to_doc(r) for r in rows]
        if role is None:
            return docs, 0
        allowed = [d for d in docs if can_role_access(role, d.team, d.sensitivity)]
        return allowed, len(docs) - len(allowed)

    def get_document(self, doc_id: str) -> DocumentRecord | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return self._row_to_doc(row) if row else None

    # --- Graph Nodes & Edges ---
    def upsert_node(self, node: GraphNode) -> None:
        with self._conn() as conn:
            existing = conn.execute("SELECT properties_json FROM nodes WHERE id = ?", (node.id,)).fetchone()
            props = dict(node.properties)
            if existing:
                old_props = json.loads(existing["properties_json"])
                old_props.update(props)
                props = old_props
            conn.execute(
                """
                INSERT OR REPLACE INTO nodes (id, label, node_type, properties_json)
                VALUES (?, ?, ?, ?)
                """,
                (node.id, node.label, node.node_type, json.dumps(props)),
            )

    def upsert_edge(self, edge: GraphEdge) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO edges (id, source, target, relation, weight, doc_id, timestamp, properties_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    edge.id,
                    edge.source,
                    edge.target,
                    edge.relation,
                    edge.weight,
                    edge.doc_id,
                    edge.timestamp,
                    json.dumps(edge.properties),
                ),
            )

    def get_graph(self, role: UserRole | None = None) -> tuple[list[GraphNode], list[GraphEdge], int]:
        allowed_doc_ids: set[str] | None = None
        redacted_count = 0
        if role is not None:
            allowed_docs, redacted_count = self.list_documents(role)
            allowed_doc_ids = {d.id for d in allowed_docs}

        with self._conn() as conn:
            node_rows = conn.execute("SELECT * FROM nodes").fetchall()
            edge_rows = conn.execute("SELECT * FROM edges").fetchall()

        edges: list[GraphEdge] = []
        for r in edge_rows:
            doc_id = r["doc_id"]
            if allowed_doc_ids is not None and doc_id is not None and doc_id not in allowed_doc_ids:
                continue
            edges.append(
                GraphEdge(
                    id=r["id"],
                    source=r["source"],
                    target=r["target"],
                    relation=r["relation"],
                    weight=r["weight"],
                    doc_id=doc_id,
                    timestamp=r["timestamp"],
                    properties=json.loads(r["properties_json"]),
                )
            )

        active_node_ids = {e.source for e in edges} | {e.target for e in edges}
        nodes: list[GraphNode] = []
        for r in node_rows:
            props = json.loads(r["properties_json"])
            node_doc_id = props.get("doc_id")
            if allowed_doc_ids is not None:
                if node_doc_id and node_doc_id not in allowed_doc_ids:
                    continue
                if r["node_type"] == "document" and node_doc_id not in allowed_doc_ids:
                    continue
                # Hide orphaned nodes whose only evidence came from restricted docs
                if r["id"] not in active_node_ids and r["node_type"] in ("decision", "document"):
                    continue
            nodes.append(
                GraphNode(
                    id=r["id"],
                    label=r["label"],
                    node_type=r["node_type"],
                    properties=props,
                )
            )
        return nodes, edges, redacted_count

    def get_neighbors(self, node_id: str, hops: int = 1, role: UserRole | None = None) -> dict:
        nodes, edges, _ = self.get_graph(role)
        node_map = {n.id: n for n in nodes}
        if node_id not in node_map:
            return {"center": None, "nodes": [], "edges": []}

        visited = {node_id}
        frontier = {node_id}
        for _ in range(max(1, hops)):
            next_frontier: set[str] = set()
            for e in edges:
                if e.source in frontier and e.target not in visited:
                    next_frontier.add(e.target)
                if e.target in frontier and e.source not in visited:
                    next_frontier.add(e.source)
            visited |= next_frontier
            frontier = next_frontier

        sub_nodes = [node_map[nid] for nid in visited if nid in node_map]
        sub_edges = [e for e in edges if e.source in visited and e.target in visited]
        return {
            "center": node_map[node_id],
            "nodes": sub_nodes,
            "edges": sub_edges,
        }

    # --- Claims & Memory Evolution ---
    def save_claim(self, claim: ClaimRecord) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO claims
                (id, subject, predicate, value, statement, status, valid_from, valid_to, superseded_by,
                 doc_id, doc_title, author, team, sensitivity, confidence)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    claim.id,
                    claim.subject,
                    claim.predicate,
                    claim.value,
                    claim.statement,
                    claim.status,
                    claim.valid_from,
                    claim.valid_to,
                    claim.superseded_by,
                    claim.doc_id,
                    claim.doc_title,
                    claim.author,
                    claim.team,
                    claim.sensitivity.value,
                    claim.confidence,
                ),
            )

    def _row_to_claim(self, r: sqlite3.Row) -> ClaimRecord:
        return ClaimRecord(
            id=r["id"],
            subject=r["subject"],
            predicate=r["predicate"],
            value=r["value"],
            statement=r["statement"],
            status=r["status"],
            valid_from=r["valid_from"],
            valid_to=r["valid_to"],
            superseded_by=r["superseded_by"],
            doc_id=r["doc_id"],
            doc_title=r["doc_title"],
            author=r["author"],
            team=r["team"],
            sensitivity=SensitivityLevel(r["sensitivity"]),
            confidence=r["confidence"],
        )

    def list_claims(self, role: UserRole | None = None) -> tuple[list[ClaimRecord], int]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM claims ORDER BY valid_from ASC, id ASC").fetchall()
        claims = [self._row_to_claim(r) for r in rows]
        if role is None:
            return claims, 0
        allowed = [c for c in claims if can_role_access(role, c.team, c.sensitivity)]
        return allowed, len(claims) - len(allowed)

    def update_claim_status(
        self, claim_id: str, status: str, valid_to: str | None = None, superseded_by: str | None = None
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE claims
                SET status = ?, valid_to = COALESCE(?, valid_to), superseded_by = COALESCE(?, superseded_by)
                WHERE id = ?
                """,
                (status, valid_to, superseded_by, claim_id),
            )

    # --- Decisions ---
    def save_decision(self, dec: DecisionRecord) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO decisions
                (id, title, summary, rationale, alternatives_json, tradeoffs, owner, approvers_json,
                 project, team, timestamp, status, superseded_by, source_doc_id, source_doc_title,
                 sensitivity, impacted_entities_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dec.id,
                    dec.title,
                    dec.summary,
                    dec.rationale,
                    json.dumps([a.model_dump() for a in dec.alternatives]),
                    dec.tradeoffs,
                    dec.owner,
                    json.dumps(dec.approvers),
                    dec.project,
                    dec.team,
                    dec.timestamp,
                    dec.status,
                    dec.superseded_by,
                    dec.source_doc_id,
                    dec.source_doc_title,
                    dec.sensitivity.value,
                    json.dumps(dec.impacted_entities),
                ),
            )

    def _row_to_decision(self, r: sqlite3.Row) -> DecisionRecord:
        return DecisionRecord(
            id=r["id"],
            title=r["title"],
            summary=r["summary"],
            rationale=r["rationale"],
            alternatives=[AlternativeOption(**a) for a in json.loads(r["alternatives_json"])],
            tradeoffs=r["tradeoffs"],
            owner=r["owner"],
            approvers=json.loads(r["approvers_json"]),
            project=r["project"],
            team=r["team"],
            timestamp=r["timestamp"],
            status=r["status"],
            superseded_by=r["superseded_by"],
            source_doc_id=r["source_doc_id"],
            source_doc_title=r["source_doc_title"],
            sensitivity=SensitivityLevel(r["sensitivity"]),
            impacted_entities=json.loads(r["impacted_entities_json"]),
        )

    def list_decisions(self, role: UserRole | None = None) -> tuple[list[DecisionRecord], int]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM decisions ORDER BY timestamp DESC, id DESC").fetchall()
        decisions = [self._row_to_decision(r) for r in rows]
        if role is None:
            return decisions, 0
        allowed = [d for d in decisions if can_role_access(role, d.team, d.sensitivity)]
        return allowed, len(decisions) - len(allowed)

    def update_decision_status(self, dec_id: str, status: str, superseded_by: str | None = None) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE decisions SET status = ?, superseded_by = COALESCE(?, superseded_by) WHERE id = ?",
                (status, superseded_by, dec_id),
            )

    # --- Conflicts ---
    def save_conflict(self, conflict: ConflictRecord) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO conflicts
                (id, subject, predicate, severity, description, claim_a_id, claim_b_id, status, resolution_note, detected_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conflict.id,
                    conflict.subject,
                    conflict.predicate,
                    conflict.severity,
                    conflict.description,
                    conflict.claim_a_id,
                    conflict.claim_b_id,
                    conflict.status,
                    conflict.resolution_note,
                    conflict.detected_at,
                ),
            )

    def list_conflicts(self, role: UserRole | None = None) -> tuple[list[ConflictRecord], int]:
        all_claims, _ = self.list_claims(None)
        claim_map = {c.id: c for c in all_claims}

        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM conflicts ORDER BY detected_at DESC, id DESC").fetchall()

        conflicts: list[ConflictRecord] = []
        redacted = 0
        for r in rows:
            ca = claim_map.get(r["claim_a_id"])
            cb = claim_map.get(r["claim_b_id"])
            if role is not None:
                if ca and not can_role_access(role, ca.team, ca.sensitivity):
                    redacted += 1
                    continue
                if cb and not can_role_access(role, cb.team, cb.sensitivity):
                    redacted += 1
                    continue
            conflicts.append(
                ConflictRecord(
                    id=r["id"],
                    subject=r["subject"],
                    predicate=r["predicate"],
                    severity=r["severity"],
                    description=r["description"],
                    claim_a_id=r["claim_a_id"],
                    claim_b_id=r["claim_b_id"],
                    claim_a=ca,
                    claim_b=cb,
                    status=r["status"],
                    resolution_note=r["resolution_note"],
                    detected_at=r["detected_at"],
                )
            )
        return conflicts, redacted

    def resolve_conflict(self, conflict_id: str, status: str, note: str) -> ConflictRecord | None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE conflicts SET status = ?, resolution_note = ? WHERE id = ?",
                (status, note, conflict_id),
            )
        conflicts, _ = self.list_conflicts(None)
        for c in conflicts:
            if c.id == conflict_id:
                return c
        return None

    # --- Audit Logging ---
    def log_audit(self, role: UserRole, action: str, detail: str, redacted_count: int = 0) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO audit_logs (timestamp, role, action, detail, redacted_count) VALUES (?, ?, ?, ?, ?)",
                (datetime.now(timezone.utc).isoformat(), role.value, action, detail, redacted_count),
            )

    def list_audit_logs(self, limit: int = 50) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # --- Action Items & Productivity ---
    def save_action_item(self, item: ActionItemRecord) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO action_items
                (id, task, owner, team, priority, status, due_date, project, source_doc_id, source_doc_title, timestamp, sensitivity)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.task,
                    item.owner,
                    item.team,
                    item.priority,
                    item.status,
                    item.due_date,
                    item.project,
                    item.source_doc_id,
                    item.source_doc_title,
                    item.timestamp,
                    item.sensitivity.value,
                ),
            )

    def list_action_items(self, role: UserRole | None = None) -> tuple[list[ActionItemRecord], int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM action_items ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, timestamp DESC, id ASC"
            ).fetchall()
        items = [
            ActionItemRecord(
                id=r["id"],
                task=r["task"],
                owner=r["owner"],
                team=r["team"],
                priority=r["priority"],
                status=r["status"],
                due_date=r["due_date"],
                project=r["project"],
                source_doc_id=r["source_doc_id"],
                source_doc_title=r["source_doc_title"],
                timestamp=r["timestamp"],
                sensitivity=SensitivityLevel(r["sensitivity"]),
            )
            for r in rows
        ]
        if role is None:
            return items, 0
        allowed = [it for it in items if can_role_access(role, it.team, it.sensitivity)]
        return allowed, len(items) - len(allowed)

    def update_action_status(self, action_id: str, status: str) -> ActionItemRecord | None:
        with self._conn() as conn:
            conn.execute("UPDATE action_items SET status = ? WHERE id = ?", (status, action_id))
        items, _ = self.list_action_items(None)
        return next((i for i in items if i.id == action_id), None)

    # --- Chat Conversations & Saved Message History ---
    def create_conversation(self, title: str, role: UserRole, model: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        conv_id = f"CONV-{uuid.uuid4().hex[:8].upper()}"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_conversations (id, title, role, last_response_id, model, created_at, updated_at)
                VALUES (?, ?, ?, NULL, ?, ?, ?)
                """,
                (conv_id, title[:120], role.value, model, now, now),
            )
        return {
            "id": conv_id,
            "title": title[:120],
            "role": role.value,
            "last_response_id": None,
            "model": model,
            "created_at": now,
            "updated_at": now,
        }

    def get_conversation(self, conversation_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM chat_conversations WHERE id = ?", (conversation_id,)).fetchone()
        return dict(row) if row else None

    def list_conversations(self, role: UserRole | None = None, limit: int = 30) -> list[dict]:
        with self._conn() as conn:
            if role is not None:
                rows = conn.execute(
                    "SELECT * FROM chat_conversations WHERE role = ? ORDER BY updated_at DESC LIMIT ?",
                    (role.value, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM chat_conversations ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_conversation_state(
        self, conversation_id: str, last_response_id: str | None, model: str, title: str | None = None
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            if title:
                conn.execute(
                    """
                    UPDATE chat_conversations
                    SET last_response_id = ?, model = ?, title = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (last_response_id, model, title[:120], now, conversation_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE chat_conversations
                    SET last_response_id = ?, model = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (last_response_id, model, now, conversation_id),
                )

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._conn() as conn:
            conn.execute("DELETE FROM chat_messages WHERE conversation_id = ?", (conversation_id,))
            cur = conn.execute("DELETE FROM chat_conversations WHERE id = ?", (conversation_id,))
            return cur.rowcount > 0

    def add_chat_message(
        self,
        conversation_id: str,
        sender: str,
        content: str,
        response_id: str | None = None,
        model: str = "",
        citations: list[dict] | None = None,
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        msg_id = f"MSG-{uuid.uuid4().hex[:8].upper()}"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (id, conversation_id, sender, content, response_id, model, citations_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (msg_id, conversation_id, sender, content, response_id, model, json.dumps(citations or []), now),
            )
            conn.execute("UPDATE chat_conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
        return {
            "id": msg_id,
            "conversation_id": conversation_id,
            "sender": sender,
            "content": content,
            "response_id": response_id,
            "model": model,
            "citations": citations or [],
            "created_at": now,
        }

    def list_chat_messages(self, conversation_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE conversation_id = ? ORDER BY created_at ASC, id ASC",
                (conversation_id,),
            ).fetchall()
        out: list[dict] = []
        for r in rows:
            d = dict(r)
            d["citations"] = json.loads(d.pop("citations_json", "[]"))
            out.append(d)
        return out

    # --- Document Library, Chunks, Categories, Tags, Jobs & Access Records ---
    def create_library_document(self, doc: dict) -> dict:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO library_documents (
                    id, original_filename, display_title, file_type, mime_type, file_size, sha256_hash,
                    upload_date, last_modified, owner_id, visibility, category, description,
                    processing_status, extraction_status, indexing_status, error_message, ocr_required,
                    storage_key, page_count, chunk_count, word_count, preview_text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc["id"],
                    doc["original_filename"],
                    doc["display_title"],
                    doc["file_type"],
                    doc["mime_type"],
                    doc["file_size"],
                    doc["sha256_hash"],
                    doc["upload_date"],
                    doc["last_modified"],
                    doc["owner_id"],
                    doc.get("visibility", "private"),
                    doc.get("category", "Other"),
                    doc.get("description", ""),
                    doc.get("processing_status", "uploaded"),
                    doc.get("extraction_status", "pending"),
                    doc.get("indexing_status", "pending"),
                    doc.get("error_message", ""),
                    int(bool(doc.get("ocr_required", False))),
                    doc["storage_key"],
                    doc.get("page_count", 0),
                    doc.get("chunk_count", 0),
                    doc.get("word_count", 0),
                    doc.get("preview_text", ""),
                ),
            )
            for tag in doc.get("tags", []):
                clean_tag = str(tag).strip()
                if clean_tag:
                    conn.execute(
                        "INSERT INTO document_tags (id, document_id, tag) VALUES (?, ?, ?)",
                        (f"TAG-{uuid.uuid4().hex[:8].upper()}", doc["id"], clean_tag),
                    )
        return self.get_library_document(doc["id"]) or doc

    def _hydrate_library_doc(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
        d = dict(row)
        d["ocr_required"] = bool(d.get("ocr_required", 0))
        tag_rows = conn.execute("SELECT tag FROM document_tags WHERE document_id = ? ORDER BY tag ASC", (d["id"],)).fetchall()
        d["tags"] = [r["tag"] for r in tag_rows]
        # Never expose internal storage_key in public API objects unless internal helper uses it
        return d

    def get_library_document(self, doc_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM library_documents WHERE id = ?", (doc_id,)).fetchone()
            if not row:
                return None
            return self._hydrate_library_doc(conn, row)

    def find_duplicate_library_document(self, owner_id: str, sha256_hash: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM library_documents
                WHERE owner_id = ? AND sha256_hash = ? AND processing_status != 'failed'
                LIMIT 1
                """,
                (owner_id, sha256_hash),
            ).fetchone()
            return self._hydrate_library_doc(conn, row) if row else None

    def update_library_document(self, doc_id: str, **fields: object) -> dict | None:
        allowed_cols = {
            "display_title",
            "category",
            "description",
            "visibility",
            "last_modified",
            "processing_status",
            "extraction_status",
            "indexing_status",
            "error_message",
            "ocr_required",
            "page_count",
            "chunk_count",
            "word_count",
            "preview_text",
        }
        updates: dict[str, object] = {}
        for k, v in fields.items():
            if k in allowed_cols:
                updates[k] = int(bool(v)) if k == "ocr_required" else v
        tags = fields.get("tags")

        with self._conn() as conn:
            if updates:
                set_clause = ", ".join(f"{col} = ?" for col in updates)
                params = [*updates.values(), doc_id]
                conn.execute(f"UPDATE library_documents SET {set_clause} WHERE id = ?", params)
            if isinstance(tags, list):
                conn.execute("DELETE FROM document_tags WHERE document_id = ?", (doc_id,))
                seen: set[str] = set()
                for t in tags:
                    ct = str(t).strip()
                    if ct and ct.lower() not in seen:
                        seen.add(ct.lower())
                        conn.execute(
                            "INSERT INTO document_tags (id, document_id, tag) VALUES (?, ?, ?)",
                            (f"TAG-{uuid.uuid4().hex[:8].upper()}", doc_id, ct),
                        )
        return self.get_library_document(doc_id)

    def list_library_documents(
        self,
        owner_id: str,
        search: str = "",
        category: str = "",
        file_type: str = "",
        status: str = "",
        sort_by: str = "upload_desc",
    ) -> list[dict]:
        sql = "SELECT * FROM library_documents WHERE (owner_id = ? OR visibility = 'shared')"
        params: list[object] = [owner_id]
        if category and category.lower() != "all":
            sql += " AND LOWER(category) = LOWER(?)"
            params.append(category)
        if file_type and file_type.lower() != "all":
            sql += " AND LOWER(file_type) = LOWER(?)"
            params.append(file_type)
        if status and status.lower() != "all":
            sql += " AND LOWER(processing_status) = LOWER(?)"
            params.append(status)
        if search.strip():
            like = f"%{search.strip().lower()}%"
            sql += (
                " AND (LOWER(original_filename) LIKE ? OR LOWER(display_title) LIKE ? "
                "OR LOWER(description) LIKE ? OR EXISTS (SELECT 1 FROM document_tags dt WHERE dt.document_id = library_documents.id AND LOWER(dt.tag) LIKE ?))"
            )
            params.extend([like, like, like, like])

        order_map = {
            "upload_desc": "ORDER BY upload_date DESC, id DESC",
            "upload_asc": "ORDER BY upload_date ASC, id ASC",
            "title_asc": "ORDER BY LOWER(display_title) ASC",
            "size_desc": "ORDER BY file_size DESC",
        }
        sql += f" {order_map.get(sort_by, 'ORDER BY upload_date DESC, id DESC')}"

        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._hydrate_library_doc(conn, r) for r in rows]

    def get_library_overview(self, owner_id: str) -> dict:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT file_size, processing_status FROM library_documents WHERE (owner_id = ? OR visibility = 'shared')",
                (owner_id,),
            ).fetchall()
        total = len(rows)
        storage_bytes = sum(int(r["file_size"]) for r in rows)
        indexed = sum(1 for r in rows if r["processing_status"] == "indexed")
        failed = sum(1 for r in rows if r["processing_status"] == "failed")
        processing = sum(
            1
            for r in rows
            if r["processing_status"] in ("uploading", "uploaded", "extracting", "chunking", "indexing")
        )
        return {
            "total_documents": total,
            "total_storage_bytes": storage_bytes,
            "indexed_documents": indexed,
            "processing_documents": processing,
            "failed_documents": failed,
        }

    def delete_library_document(self, doc_id: str) -> bool:
        with self._conn() as conn:
            conn.execute("DELETE FROM document_chunks WHERE document_id = ?", (doc_id,))
            conn.execute("DELETE FROM document_tags WHERE document_id = ?", (doc_id,))
            conn.execute("DELETE FROM document_processing_jobs WHERE document_id = ?", (doc_id,))
            cur = conn.execute("DELETE FROM library_documents WHERE id = ?", (doc_id,))
            return cur.rowcount > 0

    def replace_document_chunks(self, doc_id: str, chunks: list[dict]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute("DELETE FROM document_chunks WHERE document_id = ?", (doc_id,))
            for ch in chunks:
                conn.execute(
                    """
                    INSERT INTO document_chunks (id, document_id, chunk_index, page_number, section_label, content, token_count, tf_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ch["id"],
                        doc_id,
                        ch["chunk_index"],
                        ch.get("page_number"),
                        ch.get("section_label", ""),
                        ch["content"],
                        ch.get("token_count", 0),
                        json.dumps(ch.get("tf", {})),
                        now,
                    ),
                )

    def list_document_chunks(self, doc_ids: list[str] | None = None) -> list[dict]:
        with self._conn() as conn:
            if doc_ids is not None:
                if not doc_ids:
                    return []
                placeholders = ",".join("?" for _ in doc_ids)
                rows = conn.execute(
                    f"SELECT * FROM document_chunks WHERE document_id IN ({placeholders}) ORDER BY document_id, chunk_index ASC",
                    doc_ids,
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM document_chunks ORDER BY document_id, chunk_index ASC").fetchall()
        out: list[dict] = []
        for r in rows:
            d = dict(r)
            d["tf"] = json.loads(d.pop("tf_json", "{}"))
            out.append(d)
        return out

    def record_processing_job(
        self, document_id: str, stage: str, status: str, progress_pct: int, detail: str = ""
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        job_id = f"JOB-{uuid.uuid4().hex[:8].upper()}"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO document_processing_jobs (id, document_id, stage, status, progress_pct, detail, started_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job_id, document_id, stage, status, progress_pct, detail, now, now),
            )
        return {
            "id": job_id,
            "document_id": document_id,
            "stage": stage,
            "status": status,
            "progress_pct": progress_pct,
            "detail": detail,
            "started_at": now,
            "updated_at": now,
        }

    def list_processing_jobs(self, document_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM document_processing_jobs WHERE document_id = ? ORDER BY started_at ASC, id ASC",
                (document_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_categories(self, owner_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM document_categories
                WHERE owner_id = '__global__' OR owner_id = ?
                ORDER BY is_default DESC, LOWER(name) ASC
                """,
                (owner_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_category(self, name: str, owner_id: str) -> dict:
        clean = name.strip()[:48]
        now = datetime.now(timezone.utc).isoformat()
        cat_id = f"CAT-{uuid.uuid4().hex[:8].upper()}"
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM document_categories WHERE LOWER(name) = LOWER(?) AND (owner_id = '__global__' OR owner_id = ?)",
                (clean, owner_id),
            ).fetchone()
            if existing:
                return dict(existing)
            conn.execute(
                "INSERT INTO document_categories (id, name, owner_id, is_default, created_at) VALUES (?, ?, ?, 0, ?)",
                (cat_id, clean, owner_id, now),
            )
        return {"id": cat_id, "name": clean, "owner_id": owner_id, "is_default": 0, "created_at": now}

    def log_document_access(
        self, document_id: str, user_id: str, action: str, allowed: bool, detail: str = ""
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO document_access_records (document_id, user_id, action, allowed, detail, timestamp)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (document_id, user_id, action, int(bool(allowed)), detail, now),
            )
