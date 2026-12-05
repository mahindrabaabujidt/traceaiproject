"""Hybrid AI Engine: Adaption Labs, Gemini, OpenAI REST providers with deterministic offline fallback."""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from .config import get_adaption_settings, mask_secret_in_text
from .models import (
    ActionItemRecord,
    Citation,
    ClaimRecord,
    ConflictRecord,
    DecisionRecord,
    DiscoveryInsight,
    DocumentInput,
    DocumentRecord,
    RoleProfile,
    UserRole,
)


ADAPTION_PRESET_MODELS: list[dict[str, str]] = [
    {"id": "deepseek-v4-flash", "label": "DeepSeek V4 Flash (Fast & Productive)"},
    {"id": "qwen3.5-397b", "label": "Qwen 3.5 397B (Deep Reasoning)"},
    {"id": "gemma-4-31b-it", "label": "Gemma 4 31B IT (Balanced)"},
    {"id": "glm-5.3-flash", "label": "GLM 5.3 Flash (Low Latency)"},
    {"id": "glm-5.2", "label": "GLM 5.2 (General Purpose)"},
]


class HybridLLMClient:
    """Routes extraction, Q&A synthesis, and productivity briefings to Adaption Labs, Gemini, OpenAI, or Offline Engine."""

    def __init__(self) -> None:
        ad_cfg = get_adaption_settings()
        self.provider: str = os.getenv("ECHO_LLM_PROVIDER", "auto")
        self.adaption_api_key: str = ad_cfg["api_key"]
        self.adaption_base_url: str = ad_cfg["base_url"]
        self.adaption_model: str = ad_cfg["model"]
        self.gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
        self.openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
        self.gemini_model: str = os.getenv("ECHO_GEMINI_MODEL", "gemini-2.5-flash")
        self.openai_model: str = os.getenv("ECHO_OPENAI_MODEL", "gpt-4o-mini")
        self.last_error: str | None = None

    def configure(
        self,
        provider: str = "auto",
        adaption_api_key: str | None = None,
        adaption_model: str = "deepseek-v4-flash",
        adaption_base_url: str = "https://api.prod.adaptionlabs.ai/api/v1",
        gemini_api_key: str | None = None,
        openai_api_key: str | None = None,
        gemini_model: str = "gemini-2.5-flash",
        openai_model: str = "gpt-4o-mini",
    ) -> dict[str, Any]:
        self.provider = provider
        if adaption_api_key is not None:
            self.adaption_api_key = adaption_api_key.strip()
        if adaption_model:
            self.adaption_model = adaption_model.strip()
        if adaption_base_url:
            self.adaption_base_url = adaption_base_url.strip().rstrip("/")
        if gemini_api_key is not None:
            self.gemini_api_key = gemini_api_key.strip()
        if openai_api_key is not None:
            self.openai_api_key = openai_api_key.strip()
        self.gemini_model = gemini_model
        self.openai_model = openai_model
        self.last_error = None
        return self.status()

    def active_provider(self) -> str:
        if self.provider == "offline":
            return "offline"
        if self.provider == "adaption":
            return "adaption" if self.adaption_api_key else "offline"
        if self.provider == "gemini":
            return "gemini" if self.gemini_api_key else "offline"
        if self.provider == "openai":
            return "openai" if self.openai_api_key else "offline"
        # auto priority: Adaption Labs -> Gemini -> OpenAI -> Offline
        if self.adaption_api_key:
            return "adaption"
        if self.gemini_api_key:
            return "gemini"
        if self.openai_api_key:
            return "openai"
        return "offline"

    def status(self) -> dict[str, Any]:
        return {
            "configured_provider": self.provider,
            "active_provider": self.active_provider(),
            "has_adaption_key": bool(self.adaption_api_key),
            "adaption_model": self.adaption_model,
            "adaption_base_url": self.adaption_base_url,
            "has_gemini_key": bool(self.gemini_api_key),
            "has_openai_key": bool(self.openai_api_key),
            "gemini_model": self.gemini_model,
            "openai_model": self.openai_model,
            "last_error": self.last_error,
        }

    def test_connection(self) -> dict[str, Any]:
        """Run a quick live probe against the currently active provider and measure latency."""
        import time

        t0 = time.perf_counter()
        mode = self.active_provider()
        if mode == "offline":
            return {
                "ok": True,
                "provider": "offline-intelligence-engine",
                "latency_ms": 1,
                "message": "Offline deterministic engine ready (no cloud key configured).",
            }
        text, engine = self._generate_text("Reply with exactly: TRACE AI connected.", json_mode=False)
        elapsed_ms = round((time.perf_counter() - t0) * 1000)
        if text:
            return {
                "ok": True,
                "provider": engine,
                "latency_ms": elapsed_ms,
                "message": text[:160],
            }
        return {
            "ok": False,
            "provider": mode,
            "latency_ms": elapsed_ms,
            "message": self.last_error or "Connection failed; offline fallback remains active.",
        }

    def list_adaption_models(self) -> dict[str, Any]:
        """Fetch live Adaption hosted models/stacks when API key is set, else return documented presets."""
        models = list(ADAPTION_PRESET_MODELS)
        source = "presets"
        if self.adaption_api_key:
            headers = {"Authorization": f"Bearer {self.adaption_api_key}"}
            try:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.get(f"{self.adaption_base_url}/models", headers=headers)
                    resp.raise_for_status()
                    payload = resp.json()
                live_items = payload.get("data", []) if isinstance(payload, dict) else []
                seen = {m["id"] for m in models}
                live_list: list[dict[str, str]] = []
                for item in live_items:
                    mid = item.get("id") if isinstance(item, dict) else None
                    if mid:
                        live_list.append({"id": mid, "label": f"{mid} (Adaption Live)"})
                        seen.add(mid)
                if live_list:
                    models = live_list + [m for m in models if m["id"] not in {x["id"] for x in live_list}]
                    source = "live"
            except Exception as exc:
                self.last_error = f"Adaption model list fallback: {exc}"
        return {"source": source, "models": models}

    def _call_adaption(self, prompt: str, json_mode: bool = False) -> str | None:
        if not self.adaption_api_key:
            return None
        headers = {
            "Authorization": f"Bearer {self.adaption_api_key}",
            "Content-Type": "application/json",
        }
        system_inst = (
            "You are TRACE AI, an Organizational Memory & Productivity Copilot for Trace Organiser Memory. "
            "Respond concisely, cite document IDs like [DOC-001], and highlight decisions, evolution, and blockers."
        )
        if json_mode:
            system_inst += " Return valid JSON only."

        responses_payload: dict[str, Any] = {
            "model": self.adaption_model,
            "instructions": system_inst,
            "input": prompt,
            "temperature": 0.2,
        }
        try:
            with httpx.Client(timeout=25.0) as client:
                resp = client.post(f"{self.adaption_base_url}/responses", headers=headers, json=responses_payload)
                if resp.status_code in (404, 405):
                    # Fallback to OpenAI-compatible chat/completions
                    chat_payload: dict[str, Any] = {
                        "model": self.adaption_model,
                        "messages": [
                            {"role": "system", "content": system_inst},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.2,
                    }
                    if json_mode:
                        chat_payload["response_format"] = {"type": "json_object"}
                    resp = client.post(f"{self.adaption_base_url}/chat/completions", headers=headers, json=chat_payload)
                    resp.raise_for_status()
                    chat_data = resp.json()
                    text = chat_data["choices"][0]["message"]["content"].strip()
                    self.last_error = None
                    return text or None

                resp.raise_for_status()
                data = resp.json()
                if isinstance(data.get("output_text"), str) and data["output_text"].strip():
                    self.last_error = None
                    return data["output_text"].strip()
                chunks: list[str] = []
                for out_item in data.get("output", []) or []:
                    for part in out_item.get("content", []) or []:
                        if isinstance(part, dict) and isinstance(part.get("text"), str):
                            chunks.append(part["text"])
                text = "\n".join(chunks).strip()
                self.last_error = None
                return text or None
        except Exception as exc:
            self.last_error = mask_secret_in_text(f"Adaption fallback triggered: {exc}")
            return None

    def _call_gemini(self, prompt: str, json_mode: bool = False) -> str | None:
        if not self.gemini_api_key:
            return None
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.gemini_model}:generateContent?key={self.gemini_api_key}"
        )
        gen_cfg: dict[str, Any] = {"temperature": 0.2}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
            candidates = data.get("candidates", [])
            if not candidates:
                return None
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            self.last_error = None
            return text or None
        except Exception as exc:
            self.last_error = f"Gemini fallback triggered: {exc}"
            return None

    def _call_openai(self, prompt: str, json_mode: bool = False) -> str | None:
        if not self.openai_api_key:
            return None
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.openai_api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.openai_model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are TRACE AI, an Organizational Memory Assistant. Be concise, factual, and cite document IDs.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
            text = data["choices"][0]["message"]["content"].strip()
            self.last_error = None
            return text or None
        except Exception as exc:
            self.last_error = f"OpenAI fallback triggered: {exc}"
            return None

    def _generate_text(self, prompt: str, json_mode: bool = False) -> tuple[str | None, str]:
        mode = self.active_provider()
        if mode == "adaption":
            out = self._call_adaption(prompt, json_mode=json_mode)
            if out:
                return out, f"adaption ({self.adaption_model})"
        elif mode == "gemini":
            out = self._call_gemini(prompt, json_mode=json_mode)
            if out:
                return out, f"gemini ({self.gemini_model})"
        elif mode == "openai":
            out = self._call_openai(prompt, json_mode=json_mode)
            if out:
                return out, f"openai ({self.openai_model})"
        return None, "offline-intelligence-engine"

    def extract_structured_memory(self, doc: DocumentInput) -> dict[str, Any] | None:
        """Optionally use Adaption Labs / Gemini / OpenAI to extract entities, claims, decisions, and action items."""
        if self.active_provider() == "offline":
            return None

        prompt = f"""Analyze this organizational record and return strict JSON with keys:
- "summary": 1-2 sentence summary
- "projects": list of project names mentioned
- "technologies": list of technologies/tools/systems mentioned
- "people": list of people mentioned
- "claims": list of objects with keys {{ "subject", "predicate", "value", "statement", "supersedes_hint" (boolean) }}
- "decision": null OR object {{ "title", "summary", "rationale", "tradeoffs", "project", "alternatives": [{{"option", "reason_rejected"}}], "impacted_entities": [] }}
- "action_items": list of objects with keys {{ "task", "owner", "priority" ("high"|"medium"|"low"), "due_date" (string or "") }}

Document Metadata:
Title: {doc.title}
Type: {doc.source_type.value}
Author: {doc.author}
Team: {doc.team}
Date: {doc.timestamp}

Content:
{doc.content}
"""
        raw, _ = self._generate_text(prompt, json_mode=True)
        if not raw:
            return None
        try:
            cleaned = re.sub(r"^```json\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE)
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return None
        return None

    def synthesize_answer(
        self,
        question: str,
        role_profile: RoleProfile,
        citations: list[Citation],
        decisions: list[DecisionRecord],
        conflicts: list[ConflictRecord],
        evolution_claims: list[ClaimRecord],
        graph_context: dict[str, Any],
        redacted_count: int,
    ) -> tuple[str, str]:
        """Synthesize a role-personalized, citation-grounded organizational memory answer."""
        if self.active_provider() != "offline":
            context_blocks = [
                f"[{c.doc_id}] ({c.timestamp}, {c.source_type.value}, team={c.team}, author={c.author}) {c.title}\nExcerpt: {c.excerpt}"
                for c in citations[:6]
            ]
            decision_blocks = [
                f"Decision ({d.timestamp}, status={d.status}): {d.title} | Rationale: {d.rationale} | Alternatives: {[(a.option, a.reason_rejected) for a in d.alternatives]}"
                for d in decisions[:4]
            ]
            conflict_blocks = [
                f"CONFLICT [{cf.severity}]: {cf.description} ({cf.claim_a.doc_id if cf.claim_a else ''} vs {cf.claim_b.doc_id if cf.claim_b else ''})"
                for cf in conflicts[:4]
            ]
            evo_blocks = [
                f"Claim ({cl.valid_from}, {cl.status}): {cl.subject}.{cl.predicate} = {cl.value} [{cl.doc_id}]"
                for cl in evolution_claims[:6]
            ]
            prompt = f"""You are TRACE AI, an AI Organizational Memory System (Trace Organiser Memory).
Answer the user's question tailored for their role: {role_profile.label} (Team: {role_profile.team}).
Role focus: {role_profile.description}

Question: {question}

Retrieved Evidence (strictly RBAC-filtered):
{chr(10).join(context_blocks) or 'None (no matching organizational documents for this query; answer conversationally and explain how TRACE AI can help).'}

Decision Intelligence:
{chr(10).join(decision_blocks) or 'None'}

Memory Evolution Timeline:
{chr(10).join(evo_blocks) or 'None'}

Active Conflicts / Outdated Info:
{chr(10).join(conflict_blocks) or 'None'}

Instructions:
1. If evidence is provided, cite document IDs like [DOC-003] and explain decision rationale, evolution, or conflicts.
2. If no evidence matched (e.g. a greeting or general question), respond helpfully as TRACE AI without inventing organizational facts.
3. Keep it structured and tailored to the user's role.
"""
            llm_answer, engine = self._generate_text(prompt, json_mode=False)
            if llm_answer:
                return llm_answer, engine

        return (
            self._deterministic_synthesize(
                question=question,
                role_profile=role_profile,
                citations=citations,
                decisions=decisions,
                conflicts=conflicts,
                evolution_claims=evolution_claims,
                graph_context=graph_context,
                redacted_count=redacted_count,
            ),
            "offline-intelligence-engine",
        )

    def synthesize_briefing(
        self,
        role_profile: RoleProfile,
        recent_docs: list[DocumentRecord],
        open_actions: list[ActionItemRecord],
        open_conflicts: list[ConflictRecord],
        decisions: list[DecisionRecord],
        discoveries: list[DiscoveryInsight],
    ) -> tuple[str, str]:
        """Generate a role-tailored productivity catch-up briefing & prioritized execution plan."""
        if self.active_provider() != "offline":
            doc_lines = [f"- [{d.id}] ({d.timestamp}, {d.team}) {d.title}: {d.summary}" for d in recent_docs[:6]]
            act_lines = [f"- [{a.priority.upper()}] {a.task} (Owner: {a.owner}, Source: {a.source_doc_id})" for a in open_actions[:8]]
            conf_lines = [f"- [{c.severity.upper()}] {c.subject}: {c.description}" for c in open_conflicts[:4]]
            disc_lines = [f"- {ins.title}: {ins.recommendation}" for ins in discoveries[:4]]
            prompt = f"""Create an actionable, high-productivity Daily Catch-Up Briefing for: {role_profile.label} ({role_profile.team} Team).

Recent Authorized Updates:
{chr(10).join(doc_lines) or 'None'}

Open Action Items:
{chr(10).join(act_lines) or 'None'}

Unresolved Knowledge Conflicts:
{chr(10).join(conf_lines) or 'None'}

Proactive Discoveries:
{chr(10).join(disc_lines) or 'None'}

Format as concise markdown with sections:
### Top Priorities Today
### Key Decisions & Changes You Should Know
### Blockers & Conflicts to Unblock
Keep every point specific and grounded in the IDs above.
"""
            llm_brief, engine = self._generate_text(prompt, json_mode=False)
            if llm_brief:
                return llm_brief, engine

        # Deterministic high-signal briefing fallback
        lines = [f"### Productivity Catch-Up for {role_profile.label}"]
        if open_actions:
            lines.append("**Top Priorities & Open Follow-Ups:**")
            for a in open_actions[:5]:
                due = f" (Due: {a.due_date})" if a.due_date else ""
                lines.append(f"- `[{a.priority.upper()}]` {a.task} — *{a.owner}*{due} (`{a.source_doc_id}`)")
        if decisions:
            lines.append("\n**Recent Key Decisions:**")
            for d in decisions[:3]:
                lines.append(f"- **{d.title}** (`{d.source_doc_id}`, {d.timestamp}): {d.rationale}")
        if open_conflicts:
            lines.append("\n**⚠️ Blockers & Contradictions Needing Alignment:**")
            for c in open_conflicts[:3]:
                lines.append(f"- **[{c.severity.upper()}] {c.subject}**: {c.description}")
        if discoveries:
            lines.append("\n**Cross-Team Productivity Opportunities:**")
            for ins in discoveries[:2]:
                lines.append(f"- **{ins.title}**: {ins.recommendation}")
        return "\n".join(lines), "offline-intelligence-engine"

    def _deterministic_synthesize(
        self,
        question: str,
        role_profile: RoleProfile,
        citations: list[Citation],
        decisions: list[DecisionRecord],
        conflicts: list[ConflictRecord],
        evolution_claims: list[ClaimRecord],
        graph_context: dict[str, Any],
        redacted_count: int,
    ) -> str:
        if not citations and not decisions:
            msg = (
                f"No authorized records matched **\"{question}\"** for role **{role_profile.label}**."
            )
            if redacted_count > 0:
                msg += (
                    f"\n\n> **Privacy Notice:** {redacted_count} restricted or confidential record(s) "
                    f"exist in the system outside your role's clearance."
                )
            return msg

        lines: list[str] = []
        role_intro = {
            UserRole.ENGINEERING_LEAD: "Technical & Architectural Synthesis",
            UserRole.DATA_ARCHITECT: "Data Pipeline & Storage Synthesis",
            UserRole.PRODUCT_MANAGER: "Product Timeline & Stakeholder Synthesis",
            UserRole.SECURITY_OFFICER: "Security, Compliance & Risk Synthesis",
            UserRole.EXECUTIVE: "Executive Summary & Strategic Impact",
            UserRole.NEW_HIRE: "Onboarding Context & Historical Guide",
        }.get(role_profile.role, "Organizational Memory Synthesis")

        lines.append(f"### {role_intro}")

        top_cits = citations[:3]
        if top_cits:
            lead = top_cits[0]
            lines.append(
                f"Based on **{len(citations)}** authorized record(s), the most relevant evidence is in "
                f"**{lead.title}** (`{lead.doc_id}`, {lead.timestamp}, {lead.team} team): {lead.excerpt}"
            )
            if len(top_cits) > 1:
                lines.append("\n**Supporting Records:**")
                for c in top_cits[1:]:
                    lines.append(
                        f"- **[{c.doc_id}] {c.title}** ({c.timestamp}, {c.source_type.value}, *{c.author}*): {c.excerpt}"
                    )

        if decisions:
            lines.append("\n**Decision Intelligence (Why & Trade-offs):**")
            for d in decisions[:2]:
                status_tag = f" `{d.status.upper()}`"
                lines.append(f"- **{d.title}**{status_tag} (`{d.source_doc_id}`, Owner: {d.owner}): {d.rationale}")
                if d.alternatives:
                    alts = "; ".join(f"{a.option} (*rejected:* {a.reason_rejected})" for a in d.alternatives[:2])
                    lines.append(f"  - *Alternatives considered:* {alts}")
                if d.tradeoffs:
                    lines.append(f"  - *Trade-offs:* {d.tradeoffs}")

        if evolution_claims:
            ordered = sorted(evolution_claims, key=lambda cl: cl.valid_from)
            superseded = [cl for cl in ordered if cl.status == "superseded"]
            active = [cl for cl in ordered if cl.status == "active"]
            if superseded or len(ordered) > 1:
                lines.append("\n**Memory Evolution (How This Changed Over Time):**")
                for cl in ordered[:5]:
                    badge = "CURRENT" if cl.status == "active" else cl.status.upper()
                    lines.append(
                        f"- `{cl.valid_from}` [{badge}] **{cl.subject} → {cl.predicate}**: {cl.value} (`{cl.doc_id}`)"
                    )
            elif active:
                lines.append("\n**Current Verified Facts:**")
                for cl in active[:3]:
                    lines.append(f"- **{cl.subject} → {cl.predicate}**: {cl.value} (`{cl.doc_id}`, {cl.valid_from})")

        open_conflicts = [cf for cf in conflicts if cf.status == "open"]
        if open_conflicts:
            lines.append("\n**⚠️ Detected Conflicts / Outdated Information:**")
            for cf in open_conflicts[:2]:
                ca_ref = f"`{cf.claim_a.doc_id}`" if cf.claim_a else "source A"
                cb_ref = f"`{cf.claim_b.doc_id}`" if cf.claim_b else "source B"
                lines.append(
                    f"- **[{cf.severity.upper()}] {cf.subject} ({cf.predicate})**: {cf.description} "
                    f"(See {ca_ref} vs {cb_ref})"
                )

        connected_entities = graph_context.get("matched_entities", [])
        if connected_entities:
            lines.append(
                f"\n**Connected Knowledge Graph Entities:** {', '.join(connected_entities[:8])}"
            )

        if redacted_count > 0:
            lines.append(
                f"\n> **Access Control Notice:** {redacted_count} higher-sensitivity document(s) matched keywords "
                f"but were withheld under your `{role_profile.role.value}` privacy clearance."
            )

        return "\n".join(lines)
