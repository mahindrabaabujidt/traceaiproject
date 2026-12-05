"""Hybrid 2-Hop GraphRAG + Synonym-Expanded BM25 Personalized Retrieval with strict RBAC filtering."""

from __future__ import annotations

import math
import re
import time
from collections import Counter
from typing import Any

from .llm import HybridLLMClient
from .models import (
    Citation,
    ClaimRecord,
    ConflictRecord,
    DecisionRecord,
    DocumentRecord,
    GraphEdge,
    GraphNode,
    QueryResponse,
    ROLE_PROFILES,
    UserRole,
)
from .store import MemoryStore


STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "in", "on", "at", "to", "for", "of", "with", "by", "from", "and", "or",
    "that", "this", "it", "as", "do", "does", "did", "we", "our", "you",
    "what", "which", "who", "how", "when", "where", "can", "about", "there",
    "any", "has", "have", "had", "will", "would", "could", "should", "why",
}

SYNONYM_GROUPS: list[set[str]] = [
    {"auth", "authentication", "jwt", "rs256", "session", "cookies", "oauth", "oauth2", "iam", "token"},
    {"database", "db", "postgres", "postgresql", "clickhouse", "olap", "oltp", "rds", "snowflake", "warehouse"},
    {"launch", "release", "ship", "deadline", "milestone", "delay", "postponed", "shifted", "schedule"},
    {"budget", "cost", "spend", "cap", "money", "pricing", "egress"},
    {"security", "soc2", "incident", "exposure", "postmortem", "audit", "pentest", "key"},
    {"sla", "uptime", "availability", "reliability", "latency", "p95"},
    {"rate", "limit", "limiter", "throttle", "throttling", "quota", "cache", "caching"},
    {"api", "endpoint", "v1", "v2", "deprecated", "deprecation", "gateway", "checkout"},
    {"retry", "storm", "timeout", "backoff", "jitter", "pool", "pgbouncer", "exhaustion", "connection"},
    {"idempotency", "duplicate", "deduplication", "double", "charge", "race", "flash"},
]

SYNONYM_MAP: dict[str, set[str]] = {}
for grp in SYNONYM_GROUPS:
    for word in grp:
        SYNONYM_MAP[word] = grp - {word}


def _stem(tok: str) -> str:
    for suf in ("ing", "tion", "ment", "ed", "es", "s"):
        if len(tok) > 5 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9_.-]+", text.lower())
    return [t for t in tokens if len(t) > 1 and t not in STOPWORDS]


def _expand_query_tokens(tokens: list[str]) -> tuple[list[str], set[str]]:
    expanded: set[str] = set()
    for t in tokens:
        st = _stem(t)
        expanded.add(st)
        for syn in SYNONYM_MAP.get(t, set()) | SYNONYM_MAP.get(st, set()):
            expanded.add(syn)
    return tokens, expanded


def _extract_best_excerpt(content: str, query_tokens: list[str], expanded_tokens: set[str]) -> str:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", content.strip()) if len(s.strip()) > 10]
    if not sentences:
        return content[:260]
    qset = set(query_tokens)
    scored: list[tuple[float, int, str]] = []
    for idx, sent in enumerate(sentences):
        stoks = set(_tokenize(sent))
        exact_hits = len(stoks & qset)
        syn_hits = len(stoks & expanded_tokens)
        score = exact_hits * 2.0 + syn_hits * 0.7
        if any(k in sent.lower() for k in ("decision:", "rationale:", "supersedes", "target launch", "sla")):
            score += 0.5
        scored.append((score, -idx, sent))
    scored.sort(reverse=True)
    best = [scored[0][2]]
    if len(scored) > 1 and scored[1][0] > 0 and len(best[0]) < 150:
        best.append(scored[1][2])
    return " ".join(best)[:320]


class HybridRetriever:
    """Combines Synonym-Expanded BM25, 2-Hop Knowledge Graph traversal, and Role-based personalization."""

    def __init__(self, store: MemoryStore, llm: HybridLLMClient) -> None:
        self.store = store
        self.llm = llm

    def query(self, question: str, role: UserRole, include_superseded: bool = True) -> QueryResponse:
        t0 = time.perf_counter()
        profile = ROLE_PROFILES[role]
        raw_tokens = _tokenize(question)
        if not raw_tokens:
            raw_tokens = re.findall(r"[a-z0-9]+", question.lower())
        q_tokens, expanded_set = _expand_query_tokens(raw_tokens)
        q_set = set(q_tokens)
        q_all_set = q_set | expanded_set
        q_bigrams = {f"{q_tokens[i]} {q_tokens[i+1]}" for i in range(len(q_tokens) - 1)}

        # 1. Strict RBAC pre-filtering BEFORE any ranking or LLM prompt construction
        allowed_docs, _ = self.store.list_documents(role)
        all_docs, _ = self.store.list_documents(None)
        allowed_ids = {d.id for d in allowed_docs}
        restricted_docs = [d for d in all_docs if d.id not in allowed_ids]

        redacted_matches = 0
        for rd in restricted_docs:
            rd_tokens = set(_tokenize(f"{rd.title} {rd.content} {' '.join(rd.tags)}"))
            if len(rd_tokens & q_all_set) >= max(1, min(2, len(q_set))):
                redacted_matches += 1

        # 2. 2-Hop Knowledge Graph expansion & Causal Path Tracing
        g_nodes, g_edges, _ = self.store.get_graph(role)
        node_map: dict[str, GraphNode] = {n.id: n for n in g_nodes}
        matched_node_ids: set[str] = set()
        matched_entity_labels: list[str] = []
        for node in g_nodes:
            ntoks = set(_tokenize(node.label))
            if ntoks & q_all_set or any(t in node.label.lower() for t in q_set if len(t) >= 3):
                matched_node_ids.add(node.id)
                if node.node_type != "document":
                    matched_entity_labels.append(node.label)

        doc_graph_weight: dict[str, float] = {}
        hop1_nodes: set[str] = set(matched_node_ids)
        hop1_edges: list[GraphEdge] = []
        for edge in g_edges:
            if edge.source in matched_node_ids or edge.target in matched_node_ids:
                hop1_nodes.add(edge.source)
                hop1_nodes.add(edge.target)
                hop1_edges.append(edge)
                if edge.doc_id:
                    doc_graph_weight[edge.doc_id] = doc_graph_weight.get(edge.doc_id, 0.0) + 1.1

        # 2nd hop for deeper multi-document connections
        neighbor_node_ids: set[str] = set(hop1_nodes)
        for edge in g_edges:
            if edge.source in hop1_nodes or edge.target in hop1_nodes:
                if edge.relation in ("SUPERSEDES", "CONFLICTS_WITH", "RECORDS_DECISION", "MADE_DECISION", "GOVERNS_PROJECT", "ABOUT_PROJECT"):
                    neighbor_node_ids.add(edge.source)
                    neighbor_node_ids.add(edge.target)
                    if edge.doc_id:
                        doc_graph_weight[edge.doc_id] = doc_graph_weight.get(edge.doc_id, 0.0) + 0.45

        # Build human-readable causal paths for explainability
        causal_paths: list[str] = []
        for e in g_edges:
            if (e.source in neighbor_node_ids and e.target in neighbor_node_ids) and e.relation in (
                "SUPERSEDES",
                "CONFLICTS_WITH",
                "MADE_DECISION",
                "GOVERNS_PROJECT",
            ):
                s_lbl = node_map[e.source].label if e.source in node_map else e.source
                t_lbl = node_map[e.target].label if e.target in node_map else e.target
                path_str = f"{s_lbl} —[{e.relation}]→ {t_lbl}"
                if path_str not in causal_paths:
                    causal_paths.append(path_str)
                if len(causal_paths) >= 6:
                    break

        # 3. Synonym-Expanded BM25 + Bigram + Role-Personalized Scoring
        N = max(1, len(allowed_docs))
        doc_tf: dict[str, Counter[str]] = {}
        df: Counter[str] = Counter()
        doc_lens: dict[str, int] = {}
        for d in allowed_docs:
            toks = _tokenize(f"{d.title} {d.title} {d.content} {' '.join(d.tags)} {d.team} {d.author}")
            stemmed = toks + [_stem(t) for t in toks]
            c = Counter(stemmed)
            doc_tf[d.id] = c
            doc_lens[d.id] = max(1, len(toks))
            for term in set(c.keys()):
                df[term] += 1
        avg_dl = sum(doc_lens.values()) / N if doc_lens else 1.0

        scored_docs: list[tuple[float, DocumentRecord]] = []
        focus_set = set(profile.focus_keywords)
        is_why_query = any(w in question.lower() for w in ("why", "reason", "rationale", "choose", "instead", "alternative"))

        for d in allowed_docs:
            tf = doc_tf[d.id]
            dl = doc_lens[d.id]
            bm25 = 0.0
            for qt in q_set:
                if qt in tf:
                    idf = math.log(1 + (N - df[qt] + 0.5) / (df[qt] + 0.5))
                    freq = tf[qt]
                    k1, b = 1.4, 0.75
                    bm25 += idf * ((freq * (k1 + 1)) / (freq + k1 * (1 - b + b * dl / avg_dl)))
            # Synonym partial boost
            syn_hits = len(set(tf.keys()) & expanded_set)
            bm25 += 0.35 * min(syn_hits, 4)

            graph_bonus = min(doc_graph_weight.get(d.id, 0.0), 2.5)
            if bm25 <= 0.1 and graph_bonus <= 0:
                continue

            score = bm25 + graph_bonus
            lower_full = f"{d.title} {d.content}".lower()
            for bg in q_bigrams:
                if bg in lower_full:
                    score += 1.4

            title_toks = set(_tokenize(d.title))
            score += 1.3 * len(title_toks & q_all_set)

            role_overlap = len(set(tf.keys()) & focus_set)
            score += 0.3 * min(role_overlap, 4)
            if d.team.lower() == profile.team.lower():
                score += 0.5
            if is_why_query and d.source_type.value == "rfc_adr":
                score += 0.75

            scored_docs.append((score, d))

        scored_docs.sort(key=lambda pair: (pair[0], pair[1].timestamp), reverse=True)
        top_docs = scored_docs[:6]
        top_doc_ids = {d.id for _, d in top_docs}

        citations = [
            Citation(
                doc_id=d.id,
                title=d.title,
                source_type=d.source_type,
                author=d.author,
                team=d.team,
                timestamp=d.timestamp,
                sensitivity=d.sensitivity,
                score=round(score, 3),
                excerpt=_extract_best_excerpt(d.content, q_tokens, expanded_set),
            )
            for score, d in top_docs
        ]

        # 4. Related Decisions (authorized only)
        allowed_decisions, _ = self.store.list_decisions(role)
        scored_decisions: list[tuple[float, DecisionRecord]] = []
        for dec in allowed_decisions:
            if not include_superseded and dec.status == "superseded":
                continue
            dtoks = set(_tokenize(f"{dec.title} {dec.summary} {dec.rationale} {dec.project} {' '.join(dec.impacted_entities)}"))
            overlap = len(dtoks & q_all_set)
            bonus = 2.2 if dec.source_doc_id in top_doc_ids else 0.0
            if overlap > 0 or bonus > 0:
                scored_decisions.append((overlap + bonus, dec))
        scored_decisions.sort(key=lambda x: (x[0], x[1].timestamp), reverse=True)
        related_decisions = [d for _, d in scored_decisions[:4]]

        # 5. Related Claims & Memory Evolution (authorized only)
        allowed_claims, _ = self.store.list_claims(role)
        relevant_subjects: set[str] = set()
        for cl in allowed_claims:
            cl_toks = set(_tokenize(f"{cl.subject} {cl.predicate} {cl.value} {cl.statement}"))
            if cl.doc_id in top_doc_ids or len(cl_toks & q_all_set) >= 1:
                relevant_subjects.add(cl.subject.lower())

        evolution_notes: list[ClaimRecord] = [
            cl
            for cl in allowed_claims
            if cl.subject.lower() in relevant_subjects
            and (include_superseded or cl.status == "active")
            and (
                cl.doc_id in top_doc_ids
                or len(set(_tokenize(f"{cl.subject} {cl.predicate} {cl.value}")) & q_all_set) >= 1
            )
        ]
        touched_keys = {(cl.subject.lower(), cl.predicate.lower()) for cl in evolution_notes}
        full_evo_chain = [
            cl
            for cl in allowed_claims
            if (cl.subject.lower(), cl.predicate.lower()) in touched_keys
            and (include_superseded or cl.status == "active")
        ]
        full_evo_chain.sort(key=lambda c: c.valid_from)

        # 6. Related Conflicts (authorized only)
        allowed_conflicts, _ = self.store.list_conflicts(role)
        related_conflicts: list[ConflictRecord] = []
        for cf in allowed_conflicts:
            cf_toks = set(_tokenize(f"{cf.subject} {cf.predicate} {cf.description}"))
            touches_top_doc = (cf.claim_a and cf.claim_a.doc_id in top_doc_ids) or (
                cf.claim_b and cf.claim_b.doc_id in top_doc_ids
            )
            if touches_top_doc or len(cf_toks & q_all_set) >= 1:
                related_conflicts.append(cf)

        sub_nodes = [n.model_dump() for n in g_nodes if n.id in neighbor_node_ids][:28]
        sub_node_ids = {n["id"] for n in sub_nodes}
        sub_edges = [
            e.model_dump() for e in g_edges if e.source in sub_node_ids and e.target in sub_node_ids
        ][:40]
        graph_context: dict[str, Any] = {
            "matched_entities": list(dict.fromkeys(matched_entity_labels))[:10],
            "nodes": sub_nodes,
            "edges": sub_edges,
        }

        # 7. Synthesize answer via Hybrid LLM (or deterministic fallback)
        answer, engine_used = self.llm.synthesize_answer(
            question=question,
            role_profile=profile,
            citations=citations,
            decisions=related_decisions,
            conflicts=related_conflicts,
            evolution_claims=full_evo_chain,
            graph_context=graph_context,
            redacted_count=redacted_matches,
        )

        # 8. Generate smart follow-up questions
        followups = self._build_followups(
            question=question,
            decisions=related_decisions,
            conflicts=related_conflicts,
            entities=graph_context["matched_entities"],
        )

        self.store.log_audit(
            role=role,
            action="query",
            detail=f"Q: {question[:90]} | hits={len(citations)} | engine={engine_used}",
            redacted_count=redacted_matches,
        )

        elapsed_ms = max(1, round((time.perf_counter() - t0) * 1000))
        top_score = citations[0].score if citations else 0.0
        relevance_pct = min(99, round(55 + top_score * 8)) if citations else 0
        cited_refs = sum(1 for c in citations if c.doc_id in answer)
        grounded_pct = round(100 * max(1 if citations else 0, cited_refs) / max(1, min(3, len(citations)))) if citations else 100
        overall_q = round(relevance_pct * 0.55 + min(100, grounded_pct) * 0.45) if citations else 0

        evaluation = {
            "response_time_ms": elapsed_ms,
            "citation_count": len(citations),
            "relevance_score": relevance_pct,
            "groundedness_score": min(100, grounded_pct),
            "overall_quality": overall_q,
        }

        return QueryResponse(
            answer=answer,
            engine_used=engine_used,
            role=profile,
            citations=citations,
            related_decisions=related_decisions,
            related_conflicts=related_conflicts,
            evolution_notes=full_evo_chain[:10],
            graph_context=graph_context,
            causal_paths=causal_paths,
            suggested_followups=followups,
            evaluation=evaluation,
            redacted_count=redacted_matches,
        )

    def _build_followups(
        self,
        question: str,
        decisions: list[DecisionRecord],
        conflicts: list[ConflictRecord],
        entities: list[str],
    ) -> list[str]:
        candidates: list[str] = []
        open_confs = [c for c in conflicts if c.status == "open"]
        if open_confs:
            candidates.append(f"What is causing the conflict on {open_confs[0].subject} ({open_confs[0].predicate})?")
        for d in decisions[:2]:
            if d.alternatives:
                candidates.append(f"What alternatives were rejected in {d.title} and what are the trade-offs?")
                break
        for ent in entities[:2]:
            q_cand = f"Show all historical changes and owners connected to {ent}"
            if q_cand.lower() != question.lower():
                candidates.append(q_cand)
        if len(candidates) < 3:
            candidates.append("Which teams have overlapping work or cross-team dependencies?")
        return candidates[:3]
