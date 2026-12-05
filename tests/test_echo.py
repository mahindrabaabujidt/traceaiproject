"""Comprehensive automated tests for Project Echo."""

from __future__ import annotations

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from echo.app import create_app


@pytest.fixture(autouse=True)
def _isolate_llm_offline(monkeypatch) -> None:
    """Keep offline unit tests deterministic even when .env defines ADAPTION_API_KEY."""
    monkeypatch.setenv("ECHO_LLM_PROVIDER", "offline")


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(db_path=tmp_path / "test_echo.db")
    return TestClient(app)


def test_seed_and_health(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["documents"] == 14


def test_memory_evolution_and_decision_intelligence(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    evo = client.get("/api/evolution?role=engineering_lead").json()
    auth_tracks = [t for t in evo["tracks"] if t["subject"] == "Sentinel IAM" and t["predicate"] == "auth_protocol"]
    assert auth_tracks, "Expected Sentinel IAM auth_protocol evolution track"
    versions = auth_tracks[0]["versions"]
    statuses = [v["status"] for v in versions]
    assert "superseded" in statuses
    assert "active" in statuses

    # Decision intelligence query
    q_res = client.post(
        "/api/query",
        json={"question": "Why did Sentinel IAM move away from Redis session cookies?", "role": "engineering_lead"},
    )
    assert q_res.status_code == 200
    data = q_res.json()
    assert len(data["related_decisions"]) >= 1
    assert any("RS256" in d["title"] or "JWT" in d["title"] for d in data["related_decisions"])
    assert "DOC-004" in data["answer"]


def test_rbac_privacy_and_redaction(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # New hire should NOT see confidential DOC-008 / DOC-012 or team_restricted docs
    nh_docs = client.get("/api/documents?role=new_hire").json()
    nh_ids = {d["id"] for d in nh_docs["documents"]}
    assert "DOC-008" not in nh_ids
    assert "DOC-012" not in nh_ids
    assert "DOC-006" not in nh_ids
    assert nh_docs["redacted_count"] >= 4

    # Querying for confidential info as new_hire must withhold confidential docs and report redacted_count
    nh_query = client.post(
        "/api/query",
        json={"question": "What is the cloud budget cap $48k/mo and staging key exposure postmortem?", "role": "new_hire"},
    ).json()
    assert nh_query["redacted_count"] >= 1
    cited_ids = {c["doc_id"] for c in nh_query["citations"]}
    assert "DOC-008" not in cited_ids
    assert "DOC-012" not in cited_ids

    # Security officer CAN access confidential security & executive records
    sec_query = client.post(
        "/api/query",
        json={"question": "What happened in the staging key exposure postmortem?", "role": "security_officer"},
    ).json()
    sec_cited_ids = {c["doc_id"] for c in sec_query["citations"]}
    assert "DOC-012" in sec_cited_ids


def test_conflict_detection_and_resolution(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    confs = client.get("/api/conflicts?role=product_manager").json()["conflicts"]
    open_confs = [c for c in confs if c["status"] == "open"]
    assert len(open_confs) >= 2

    target_id = open_confs[0]["id"]
    resolved = client.post(
        f"/api/conflicts/{target_id}/resolve",
        json={"resolution": "supersede_older", "note": "Aligned to latest ADR"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["conflict"]["status"] == "resolved_superseded"


def test_proactive_knowledge_discovery_and_graph(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    discoveries = client.get("/api/discoveries?role=executive").json()["discoveries"]
    categories = {d["category"] for d in discoveries}
    assert "overlap" in categories
    assert "stale_doc" in categories

    graph = client.get("/api/graph?role=engineering_lead").json()
    assert len(graph["nodes"]) >= 10
    assert len(graph["edges"]) >= 15

    # Neighbor traversal
    sub = client.get("/api/graph/neighbors/project:project_atlas?hops=1&role=product_manager")
    assert sub.status_code == 200
    assert len(sub.json()["nodes"]) >= 2


def test_live_document_ingestion_triggers_conflict_and_evolution(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Ingest a contradictory uptime SLA claim without supersession
    res = client.post(
        "/api/documents",
        json={
            "title": "Partner Integration Brief",
            "content": "Project Atlas guarantees an uptime SLA of 99.5% for partner webhooks.",
            "source_type": "email",
            "author": "Jordan Kim",
            "participants": ["Jordan Kim"],
            "team": "Product",
            "timestamp": "2026-12-04",
            "sensitivity": "internal",
            "tags": ["sla", "partner"],
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["document"]["id"] == "DOC-015"
    assert len(body["conflicts_detected"]) >= 1

    # Ingest an explicit superseding ADR
    res2 = client.post(
        "/api/documents",
        json={
            "title": "ADR-012: Update Edge Gateway Rate Limit",
            "content": "Supersedes previous quota. Decision: Increase Edge Gateway rate limit of 5,000 req/min for enterprise tiers.\nRationale: Burst traffic during Black Friday exceeded 2,000 req/min.",
            "source_type": "rfc_adr",
            "author": "Maya Lin",
            "participants": ["Maya Lin", "Devon Brooks"],
            "team": "Platform",
            "timestamp": "2026-12-05",
            "sensitivity": "internal",
            "tags": ["rate-limit"],
        },
    )
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["decision_extracted"] is not None
    assert len(body2["evolution_events"]) >= 1


def test_productivity_actions_and_role_briefing(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Ingest meeting notes with explicit Action items
    ing = client.post(
        "/api/documents",
        json={
            "title": "Sprint 14 Engineering Sync",
            "content": (
                "Action: Publish Edge Gateway v2 migration guide by December 12.\n"
                "- [ ] Rotate staging RS256 JWKS keys across EU PoPs"
            ),
            "source_type": "meeting",
            "author": "Maya Lin",
            "participants": ["Maya Lin", "Devon Brooks"],
            "team": "Platform",
            "timestamp": "2026-12-05",
            "sensitivity": "team_restricted",
            "tags": ["sprint-14"],
        },
    )
    assert ing.status_code == 200
    actions_extracted = ing.json()["actions_extracted"]
    assert len(actions_extracted) == 2

    # Engineering lead sees the team_restricted Platform tasks; new_hire does NOT
    eng_actions = client.get("/api/actions?role=engineering_lead").json()["actions"]
    nh_actions = client.get("/api/actions?role=new_hire").json()["actions"]
    eng_ids = {a["id"] for a in eng_actions}
    nh_ids = {a["id"] for a in nh_actions}
    assert actions_extracted[0]["id"] in eng_ids
    assert actions_extracted[0]["id"] not in nh_ids

    # Mark action done
    done_res = client.post(f"/api/actions/{actions_extracted[0]['id']}/status", json={"status": "done"})
    assert done_res.status_code == 200
    assert done_res.json()["action"]["status"] == "done"

    # Generate role-tailored Catch-Up Briefing
    brief = client.get("/api/briefing?role=engineering_lead")
    assert brief.status_code == 200
    bdata = brief.json()
    assert "Productivity Catch-Up" in bdata["briefing_markdown"]
    assert bdata["open_conflicts_count"] >= 1


def test_adaption_provider_config_and_responses_mock(tmp_path: Path, monkeypatch) -> None:
    client = _make_client(tmp_path)

    # Preset models available even before entering an API key
    models_res = client.get("/api/llm/adaption/models")
    assert models_res.status_code == 200
    model_ids = {m["id"] for m in models_res.json()["models"]}
    assert "deepseek-v4-flash" in model_ids
    assert "qwen3.5-397b" in model_ids

    # Configure Adaption Labs provider
    cfg = client.post(
        "/api/llm/configure",
        json={
            "provider": "adaption",
            "adaption_api_key": "pt_live_test_key",
            "adaption_model": "qwen3.5-397b",
            "adaption_base_url": "https://api.prod.adaptionlabs.ai/api/v1",
        },
    )
    assert cfg.status_code == 200
    assert cfg.json()["active_provider"] == "adaption"
    assert cfg.json()["adaption_model"] == "qwen3.5-397b"

    # Mock Adaption Responses API call on httpx.Client.post only for external Adaption URL
    import httpx

    orig_post = httpx.Client.post

    class DummyResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"output_text": "Adaption Qwen 3.5 synthesis citing [DOC-004]."}

    def selective_post(self, url, *args, **kwargs):
        if "adaptionlabs.ai" in str(url):
            return DummyResp()
        return orig_post(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "post", selective_post)

    q_res = client.post(
        "/api/query",
        json={"question": "Why did Sentinel IAM move to JWT?", "role": "engineering_lead"},
    )
    assert q_res.status_code == 200
    assert q_res.json()["engine_used"] == "adaption (qwen3.5-397b)"
    assert "DOC-004" in q_res.json()["answer"]


def test_synonym_graphrag_causal_paths_and_followups(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    # Use synonym "authentication" & "latency" without exact "Sentinel IAM" / "RS256" keywords
    res = client.post(
        "/api/query",
        json={"question": "Why did we switch authentication from cookies?", "role": "engineering_lead"},
    )
    assert res.status_code == 200
    body = res.json()
    cited_ids = {c["doc_id"] for c in body["citations"]}
    assert "DOC-004" in cited_ids
    assert len(body["causal_paths"]) >= 1
    assert len(body["suggested_followups"]) >= 1


def test_dynamic_semantic_overlap_health_export_and_llm_probe(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Check initial Memory Health Score and watch it improve after resolving a conflict
    ov_before = client.get("/api/overview?role=product_manager").json()
    score_before = ov_before["memory_health"]["score"]
    assert 0 <= score_before <= 100

    confs = client.get("/api/conflicts?role=product_manager").json()["conflicts"]
    open_conf = next(c for c in confs if c["status"] == "open")
    client.post(f"/api/conflicts/{open_conf['id']}/resolve", json={"resolution": "supersede_older", "note": "Fixed"})
    ov_after = client.get("/api/overview?role=product_manager").json()
    assert ov_after["memory_health"]["score"] > score_before

    # Ingest two novel cross-team docs on "billing webhooks" to trigger dynamic semantic overlap discovery
    client.post(
        "/api/documents",
        json={
            "title": "Billing Webhook Retry Queue",
            "content": "Platform team is building an idempotent billing webhook retry queue with dead-letter alerts and exponential backoff.",
            "source_type": "chat",
            "author": "Devon Brooks",
            "team": "Platform",
            "timestamp": "2026-12-05",
            "sensitivity": "internal",
        },
    )
    client.post(
        "/api/documents",
        json={
            "title": "Revenue Webhook Event Dispatcher",
            "content": "Data team started building a billing webhook event dispatcher with dead-letter retry queues and exponential backoff.",
            "source_type": "chat",
            "author": "Elena Rostova",
            "team": "Data",
            "timestamp": "2026-12-05",
            "sensitivity": "internal",
        },
    )
    discoveries = client.get("/api/discoveries?role=executive").json()["discoveries"]
    assert any("Semantic Cross-Team Overlap" in d["title"] or "webhook" in d["description"].lower() for d in discoveries)

    # Export Markdown report (RBAC-filtered)
    exp = client.get("/api/export?role=new_hire")
    assert exp.status_code == 200
    assert "TRACE — Organizational Memory Report" in exp.text
    assert "$48k/mo" not in exp.text

    # LLM test probe (offline mode)
    probe = client.post("/api/llm/test")
    assert probe.status_code == 200
    assert probe.json()["ok"] is True


def test_desktop_app_helpers() -> None:
    import desktop_app

    port = desktop_app.find_available_port(8910)
    assert isinstance(port, int) and port >= 8000
    runtime = desktop_app.find_app_runtime()
    assert runtime is None or runtime.exists()


def test_ppt_forgotten_discovery_analytics_and_evaluation(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Slide 05: Forgotten Knowledge Discovery across unrelated historical project report
    fg = client.post(
        "/api/discoveries/forgotten",
        json={
            "issue": "Webhook timeouts are triggering retry storms and PostgreSQL connection pool exhaustion",
            "current_project": "Project Atlas",
            "role": "engineering_lead",
        },
    )
    assert fg.status_code == 200
    fg_data = fg.json()
    assert fg_data["similar_history"][0]["doc_id"] == "DOC-013"
    assert "Customer Portal" in fg_data["connected_projects"]
    assert "PgBouncer" in fg_data["recommended_solution"]

    # Slide 04 #07: Knowledge Analytics
    an = client.get("/api/analytics?role=engineering_lead")
    assert an.status_code == 200
    an_data = an.json()
    assert "by_source" in an_data
    assert "monthly_trend" in an_data
    assert len(an_data["information_gaps"]) >= 1

    # Slide 06: AI Evaluation Benchmark Suite
    ev = client.get("/api/evaluate?role=engineering_lead")
    assert ev.status_code == 200
    ev_data = ev.json()
    assert ev_data["summary"]["total_cases"] == 5
    assert ev_data["summary"]["pass_rate_pct"] == 100


def test_adaption_chat_persistence_continuation_and_no_fake_fallback(tmp_path: Path, monkeypatch) -> None:
    import httpx

    client = _make_client(tmp_path)

    # Config endpoint reports model & configured status without ever exposing the API key
    cfg = client.get("/api/chat/config").json()
    assert cfg["configured"] is True
    assert cfg["model"] == "qwen3.5-397b"
    assert "pt_live_" not in str(cfg)

    captured_payloads: list[dict] = []
    orig_post = httpx.Client.post

    class DummyAdaptionResp:
        def __init__(self, resp_id: str, text: str) -> None:
            self.status_code = 200
            self._payload = {"id": resp_id, "model": "qwen3.5-397b", "output_text": text}

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    def mock_post(self, url, *args, **kwargs):
        if "adaptionlabs.ai" in str(url):
            body = kwargs.get("json") or {}
            captured_payloads.append(body)
            auth = (kwargs.get("headers") or {}).get("Authorization", "")
            assert auth.startswith("Bearer ")
            turn = len(captured_payloads)
            return DummyAdaptionResp(f"resp_turn_{turn}", f"Adaption real response turn {turn}.")
        return orig_post(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "post", mock_post)

    # Turn 1
    r1 = client.post(
        "/api/chat",
        json={"message": "Hello! Introduce yourself and explain how you can help me.", "role": "engineering_lead"},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    cid = b1["conversation_id"]
    assert b1["response_id"] == "resp_turn_1"
    assert b1["model"] == "qwen3.5-397b"
    assert captured_payloads[0]["store"] is True
    assert "previous_response_id" not in captured_payloads[0]

    # Turn 2 must continue conversation using previous_response_id
    r2 = client.post(
        "/api/chat",
        json={"message": "Follow up question", "conversation_id": cid, "role": "engineering_lead"},
    )
    assert r2.status_code == 200
    assert captured_payloads[1]["previous_response_id"] == "resp_turn_1"

    # Saved messages in SQLite
    detail = client.get(f"/api/conversations/{cid}").json()
    assert len(detail["messages"]) == 4

    # Missing key must return real HTTP error (no fake AI response)
    monkeypatch.setenv("ADAPTION_API_KEY", "")
    client.app.state.llm.adaption_api_key = ""
    err_res = client.post("/api/chat", json={"message": "Hello", "role": "engineering_lead"})
    assert err_res.status_code == 503
    assert "ADAPTION_API_KEY" in err_res.json()["detail"]
