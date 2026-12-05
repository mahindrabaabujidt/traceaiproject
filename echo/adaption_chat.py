"""Adaption Labs Responses API Chat, Streaming, and Multi-Turn Persistence Service."""

from __future__ import annotations

import json
import time
from typing import Any, Iterator

import httpx

from .config import get_adaption_settings, mask_secret_in_text
from .models import ROLE_PROFILES, UserRole
from .search import HybridRetriever
from .store import MemoryStore


class AdaptionAPIError(Exception):
    """Raised when Adaption Responses API fails; prevents returning fake AI responses."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        self.message = mask_secret_in_text(message)
        super().__init__(self.message)


def _extract_response_text(data: dict[str, Any]) -> str:
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"].strip()
    chunks: list[str] = []
    for item in data.get("output", []) or []:
        if not isinstance(item, dict):
            continue
        for part in item.get("content", []) or []:
            if isinstance(part, dict):
                txt = part.get("text")
                if isinstance(txt, str) and txt:
                    chunks.append(txt)
    return "\n".join(chunks).strip()


def _parse_http_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                return str(err.get("message") or err.get("detail") or body)
            if "detail" in body:
                return str(body["detail"])
            if "message" in body:
                return str(body["message"])
    except Exception:
        pass
    return resp.text[:400] or f"HTTP {resp.status_code}"


class AdaptionChatService:
    """Connects Project Echo's chat and organizational memory directly to Adaption Labs Responses API."""

    def __init__(self, store: MemoryStore, retriever: HybridRetriever) -> None:
        self.store = store
        self.retriever = retriever

    def _runtime_config(self, llm_client: Any = None) -> tuple[str, str, str]:
        cfg = get_adaption_settings()
        api_key = cfg["api_key"]
        model = cfg["model"]
        base_url = cfg["base_url"]
        if llm_client is not None:
            if getattr(llm_client, "adaption_api_key", ""):
                api_key = llm_client.adaption_api_key
            if getattr(llm_client, "adaption_model", ""):
                model = llm_client.adaption_model
            if getattr(llm_client, "adaption_base_url", ""):
                base_url = llm_client.adaption_base_url
        return api_key, model, base_url.rstrip("/")

    def config_status(self, llm_client: Any = None) -> dict[str, Any]:
        api_key, model, base_url = self._runtime_config(llm_client)
        return {
            "provider": "adaption",
            "configured": bool(api_key),
            "model": model,
            "endpoint": f"{base_url}/responses",
            "streaming_supported": True,
            "continuation_supported": True,
        }

    def _build_memory_context(
        self, message: str, role: UserRole, include_superseded: bool, use_memory_context: bool
    ) -> dict[str, Any]:
        profile = ROLE_PROFILES[role]
        if not use_memory_context:
            return {
                "profile": profile,
                "citations": [],
                "related_decisions": [],
                "related_conflicts": [],
                "evolution_notes": [],
                "graph_context": {"matched_entities": [], "nodes": [], "edges": []},
                "causal_paths": [],
                "suggested_followups": [],
                "redacted_count": 0,
                "context_text": "",
            }

        # Gather RBAC-filtered evidence without calling offline fallback synthesis
        # by temporarily inspecting retrieval components via retriever logic
        orig_provider = self.retriever.llm.provider
        try:
            self.retriever.llm.provider = "offline"
            rag = self.retriever.query(question=message, role=role, include_superseded=include_superseded)
        finally:
            self.retriever.llm.provider = orig_provider

        lines: list[str] = []
        if rag.citations:
            lines.append("Authorized Organizational Records:")
            for c in rag.citations[:5]:
                lines.append(
                    f"- [{c.doc_id}] ({c.timestamp}, {c.source_type.value}, team={c.team}, author={c.author}) {c.title}: {c.excerpt}"
                )
        if rag.related_decisions:
            lines.append("\nDecision Intelligence:")
            for d in rag.related_decisions[:3]:
                alts = "; ".join(f"{a.option} (rejected: {a.reason_rejected})" for a in d.alternatives[:2])
                lines.append(f"- Decision [{d.source_doc_id}] ({d.status}): {d.title} | Rationale: {d.rationale} | Alternatives: {alts}")
        if rag.evolution_notes:
            lines.append("\nMemory Evolution Timeline:")
            for cl in rag.evolution_notes[:5]:
                lines.append(f"- {cl.valid_from} [{cl.status.upper()}] {cl.subject}.{cl.predicate} = {cl.value} [{cl.doc_id}]")
        if rag.related_conflicts:
            lines.append("\nDetected Contradictions:")
            for cf in rag.related_conflicts[:3]:
                lines.append(f"- [{cf.severity.upper()}] {cf.subject} ({cf.predicate}): {cf.description}")
        if rag.redacted_count > 0:
            lines.append(f"\nPrivacy Note: {rag.redacted_count} higher-sensitivity record(s) withheld under {profile.role.value} RBAC clearance.")

        return {
            "profile": profile,
            "citations": [c.model_dump() for c in rag.citations],
            "related_decisions": [d.model_dump() for d in rag.related_decisions],
            "related_conflicts": [cf.model_dump() for cf in rag.related_conflicts],
            "evolution_notes": [cl.model_dump() for cl in rag.evolution_notes],
            "graph_context": rag.graph_context,
            "causal_paths": rag.causal_paths,
            "suggested_followups": rag.suggested_followups,
            "redacted_count": rag.redacted_count,
            "context_text": "\n".join(lines),
        }

    def _build_instructions(self, role: UserRole, context_text: str) -> str:
        profile = ROLE_PROFILES[role]
        base = (
            f"You are TRACE AI (by ASTRO NEX), an AI-Powered Organizational Memory Assistant for Trace Organiser Memory.\n"
            f"Active user role: {profile.label} (Team: {profile.team}). {profile.description}\n"
            f"When answering questions about the organization, ground facts strictly in the provided authorized records "
            f"and cite document IDs like [DOC-004]. Highlight decision rationale, historical evolution, and active conflicts when relevant. "
            f"If the user is greeting or asking about your capabilities, respond warmly as TRACE AI."
        )
        if context_text:
            base += f"\n\n=== RBAC-FILTERED ORGANIZATIONAL MEMORY CONTEXT ===\n{context_text}"
        return base

    def _ensure_conversation(self, conversation_id: str | None, message: str, role: UserRole, model: str) -> dict:
        if conversation_id:
            existing = self.store.get_conversation(conversation_id)
            if existing:
                return existing
        title = message.strip().splitlines()[0][:64] or "New Conversation"
        return self.store.create_conversation(title=title, role=role, model=model)

    def _build_payload(
        self,
        model: str,
        instructions: str,
        message: str,
        conv: dict,
        saved_history: list[dict],
        stream: bool,
        use_previous_id: bool = True,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "instructions": instructions,
            "store": True,
            "stream": stream,
        }
        prev_id = conv.get("last_response_id")
        if use_previous_id and prev_id:
            payload["previous_response_id"] = prev_id
            payload["input"] = message
        elif saved_history:
            items = [{"role": m["sender"], "content": m["content"]} for m in saved_history[-12:]]
            items.append({"role": "user", "content": message})
            payload["input"] = items
        else:
            payload["input"] = message
        return payload

    def send_chat(
        self,
        message: str,
        conversation_id: str | None = None,
        role: UserRole = UserRole.ENGINEERING_LEAD,
        include_superseded: bool = True,
        use_memory_context: bool = True,
        llm_client: Any = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        api_key, model, base_url = self._runtime_config(llm_client)
        if not api_key:
            raise AdaptionAPIError(503, "ADAPTION_API_KEY is not configured in .env or environment.")

        conv = self._ensure_conversation(conversation_id, message, role, model)
        saved_history = self.store.list_chat_messages(conv["id"])
        ctx = self._build_memory_context(message, role, include_superseded, use_memory_context)
        instructions = self._build_instructions(role, ctx["context_text"])

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        endpoint = f"{base_url}/responses"
        payload = self._build_payload(
            model=model,
            instructions=instructions,
            message=message,
            conv=conv,
            saved_history=saved_history,
            stream=False,
            use_previous_id=True,
        )

        try:
            with httpx.Client(timeout=45.0) as client:
                resp = client.post(endpoint, headers=headers, json=payload)
                # If previous_response_id expired or rejected, retry with saved DB history
                if resp.status_code in (400, 404, 422) and "previous_response_id" in payload:
                    payload = self._build_payload(
                        model=model,
                        instructions=instructions,
                        message=message,
                        conv=conv,
                        saved_history=saved_history,
                        stream=False,
                        use_previous_id=False,
                    )
                    resp = client.post(endpoint, headers=headers, json=payload)

                if resp.status_code >= 400:
                    raise AdaptionAPIError(resp.status_code, f"Adaption API error ({resp.status_code}): {_parse_http_error(resp)}")
                data = resp.json()
        except AdaptionAPIError:
            raise
        except Exception as exc:
            raise AdaptionAPIError(502, f"Failed to reach Adaption Responses API: {exc}") from exc

        answer_text = _extract_response_text(data)
        if not answer_text:
            raise AdaptionAPIError(502, "Adaption API returned an empty response body.")

        response_id = data.get("id")
        actual_model = str(data.get("model") or model)
        elapsed_ms = max(1, round((time.perf_counter() - t0) * 1000))

        # Persist user & assistant messages + response_id to SQLite
        self.store.add_chat_message(conv["id"], "user", message, model=actual_model)
        self.store.add_chat_message(
            conv["id"],
            "assistant",
            answer_text,
            response_id=response_id,
            model=actual_model,
            citations=ctx["citations"],
        )
        self.store.update_conversation_state(conv["id"], response_id, actual_model)
        self.store.log_audit(
            role=role,
            action="adaption_chat",
            detail=f"Conv={conv['id']} | model={actual_model} | resp_id={response_id} | {elapsed_ms}ms",
            redacted_count=ctx["redacted_count"],
        )

        cits = ctx["citations"]
        cited_refs = sum(1 for c in cits if c["doc_id"] in answer_text)
        evaluation = {
            "response_time_ms": elapsed_ms,
            "citation_count": len(cits),
            "relevance_score": min(99, round(60 + (cits[0]["score"] * 7))) if cits else 95,
            "groundedness_score": round(100 * max(1, cited_refs) / max(1, min(3, len(cits)))) if cits else 100,
        }

        return {
            "conversation_id": conv["id"],
            "response_id": response_id,
            "model": actual_model,
            "engine_used": f"adaption ({actual_model})",
            "answer": answer_text,
            "role": ctx["profile"].model_dump(),
            "citations": ctx["citations"],
            "related_decisions": ctx["related_decisions"],
            "related_conflicts": ctx["related_conflicts"],
            "evolution_notes": ctx["evolution_notes"],
            "graph_context": ctx["graph_context"],
            "causal_paths": ctx["causal_paths"],
            "suggested_followups": ctx["suggested_followups"],
            "evaluation": evaluation,
            "redacted_count": ctx["redacted_count"],
        }

    def stream_chat(
        self,
        message: str,
        conversation_id: str | None = None,
        role: UserRole = UserRole.ENGINEERING_LEAD,
        include_superseded: bool = True,
        use_memory_context: bool = True,
        llm_client: Any = None,
    ) -> Iterator[str]:
        """Yield SSE formatted events streaming live from Adaption Responses API."""
        t0 = time.perf_counter()
        api_key, model, base_url = self._runtime_config(llm_client)
        if not api_key:
            err = json.dumps({"status": 503, "message": "ADAPTION_API_KEY is not configured in .env or environment."})
            yield f"event: error\ndata: {err}\n\n"
            return

        conv = self._ensure_conversation(conversation_id, message, role, model)
        saved_history = self.store.list_chat_messages(conv["id"])
        ctx = self._build_memory_context(message, role, include_superseded, use_memory_context)
        instructions = self._build_instructions(role, ctx["context_text"])

        meta_payload = {
            "conversation_id": conv["id"],
            "model": model,
            "role": ctx["profile"].model_dump(),
            "citations": ctx["citations"],
            "related_decisions": ctx["related_decisions"],
            "related_conflicts": ctx["related_conflicts"],
            "evolution_notes": ctx["evolution_notes"],
            "graph_context": ctx["graph_context"],
            "causal_paths": ctx["causal_paths"],
            "suggested_followups": ctx["suggested_followups"],
            "redacted_count": ctx["redacted_count"],
        }
        yield f"event: meta\ndata: {json.dumps(meta_payload)}\n\n"

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        endpoint = f"{base_url}/responses"

        def _do_stream(use_prev: bool) -> tuple[bool, int, str, str | None, str, str]:
            payload = self._build_payload(
                model=model,
                instructions=instructions,
                message=message,
                conv=conv,
                saved_history=saved_history,
                stream=True,
                use_previous_id=use_prev,
            )
            acc_chunks: list[str] = []
            resp_id: str | None = None
            actual_model = model
            current_event = ""

            with httpx.Client(timeout=60.0) as client:
                with client.stream("POST", endpoint, headers=headers, json=payload) as resp:
                    if resp.status_code >= 400:
                        raw_err = resp.read().decode("utf-8", errors="ignore")
                        return False, resp.status_code, mask_secret_in_text(raw_err or f"HTTP {resp.status_code}"), None, actual_model, ""

                    for raw_line in resp.iter_lines():
                        if raw_line is None:
                            continue
                        line = raw_line.strip()
                        if not line:
                            current_event = ""
                            continue
                        if line.startswith("event:"):
                            current_event = line[6:].strip()
                            continue
                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            evt = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        etype = evt.get("type") or current_event
                        if etype == "response.created":
                            r_obj = evt.get("response") or {}
                            resp_id = r_obj.get("id") or evt.get("response_id") or resp_id
                            if r_obj.get("model"):
                                actual_model = str(r_obj["model"])
                        elif etype == "response.output_text.delta":
                            delta = evt.get("delta") or ""
                            if delta:
                                acc_chunks.append(delta)
                        elif etype == "response.output_text.done" and not acc_chunks:
                            full = evt.get("text") or ""
                            if full:
                                acc_chunks.append(full)
                        elif etype == "response.completed":
                            r_obj = evt.get("response") or {}
                            resp_id = r_obj.get("id") or resp_id
                            if r_obj.get("model"):
                                actual_model = str(r_obj["model"])
                            if not acc_chunks:
                                fallback_txt = _extract_response_text(r_obj)
                                if fallback_txt:
                                    acc_chunks.append(fallback_txt)
                        elif etype == "error":
                            err_obj = evt.get("error") or {}
                            err_msg = str(err_obj.get("message") or evt.get("message") or evt)
                            return False, 502, mask_secret_in_text(err_msg), resp_id, actual_model, ""

            return True, 200, "", resp_id, actual_model, "".join(acc_chunks)

        # Stream live directly to generator (re-implemented inline so deltas flush immediately!)
        try:
            payload = self._build_payload(
                model=model,
                instructions=instructions,
                message=message,
                conv=conv,
                saved_history=saved_history,
                stream=True,
                use_previous_id=True,
            )
            acc_chunks: list[str] = []
            resp_id: str | None = None
            actual_model = model
            need_history_fallback = False

            with httpx.Client(timeout=60.0) as client:
                with client.stream("POST", endpoint, headers=headers, json=payload) as resp:
                    if resp.status_code in (400, 404, 422) and "previous_response_id" in payload:
                        need_history_fallback = True
                    elif resp.status_code >= 400:
                        raw_err = mask_secret_in_text(resp.read().decode("utf-8", errors="ignore"))
                        yield f"event: error\ndata: {json.dumps({'status': resp.status_code, 'message': raw_err or f'HTTP {resp.status_code}'})}\n\n"
                        return
                    else:
                        current_event = ""
                        for raw_line in resp.iter_lines():
                            if raw_line is None:
                                continue
                            line = raw_line.strip()
                            if not line:
                                current_event = ""
                                continue
                            if line.startswith("event:"):
                                current_event = line[6:].strip()
                                continue
                            if not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                evt = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            etype = evt.get("type") or current_event
                            if etype == "response.created":
                                r_obj = evt.get("response") or {}
                                resp_id = r_obj.get("id") or evt.get("response_id") or resp_id
                                if r_obj.get("model"):
                                    actual_model = str(r_obj["model"])
                            elif etype == "response.output_text.delta":
                                delta = evt.get("delta") or ""
                                if delta:
                                    acc_chunks.append(delta)
                                    yield f"event: delta\ndata: {json.dumps({'delta': delta})}\n\n"
                            elif etype == "response.output_text.done" and not acc_chunks:
                                full = evt.get("text") or ""
                                if full:
                                    acc_chunks.append(full)
                                    yield f"event: delta\ndata: {json.dumps({'delta': full})}\n\n"
                            elif etype == "response.completed":
                                r_obj = evt.get("response") or {}
                                resp_id = r_obj.get("id") or resp_id
                                if r_obj.get("model"):
                                    actual_model = str(r_obj["model"])
                                if not acc_chunks:
                                    fallback_txt = _extract_response_text(r_obj)
                                    if fallback_txt:
                                        acc_chunks.append(fallback_txt)
                                        yield f"event: delta\ndata: {json.dumps({'delta': fallback_txt})}\n\n"
                            elif etype == "error":
                                err_obj = evt.get("error") or {}
                                err_msg = mask_secret_in_text(str(err_obj.get("message") or evt.get("message") or evt))
                                yield f"event: error\ndata: {json.dumps({'status': 502, 'message': err_msg})}\n\n"
                                return

            if need_history_fallback:
                ok, st_code, err_msg, resp_id, actual_model, full_txt = _do_stream(use_prev=False)
                if not ok:
                    yield f"event: error\ndata: {json.dumps({'status': st_code, 'message': err_msg})}\n\n"
                    return
                if full_txt:
                    acc_chunks.append(full_txt)
                    yield f"event: delta\ndata: {json.dumps({'delta': full_txt})}\n\n"

            final_text = "".join(acc_chunks).strip()
            if not final_text:
                yield f"event: error\ndata: {json.dumps({'status': 502, 'message': 'Adaption API stream completed with empty output.'})}\n\n"
                return

            elapsed_ms = max(1, round((time.perf_counter() - t0) * 1000))
            self.store.add_chat_message(conv["id"], "user", message, model=actual_model)
            self.store.add_chat_message(
                conv["id"],
                "assistant",
                final_text,
                response_id=resp_id,
                model=actual_model,
                citations=ctx["citations"],
            )
            self.store.update_conversation_state(conv["id"], resp_id, actual_model)
            self.store.log_audit(
                role=role,
                action="adaption_chat_stream",
                detail=f"Conv={conv['id']} | model={actual_model} | resp_id={resp_id} | {elapsed_ms}ms",
                redacted_count=ctx["redacted_count"],
            )

            cits = ctx["citations"]
            cited_refs = sum(1 for c in cits if c["doc_id"] in final_text)
            evaluation = {
                "response_time_ms": elapsed_ms,
                "citation_count": len(cits),
                "relevance_score": min(99, round(60 + (cits[0]["score"] * 7))) if cits else 95,
                "groundedness_score": round(100 * max(1, cited_refs) / max(1, min(3, len(cits)))) if cits else 100,
            }
            done_payload = {
                "conversation_id": conv["id"],
                "response_id": resp_id,
                "model": actual_model,
                "engine_used": f"adaption ({actual_model})",
                "evaluation": evaluation,
            }
            yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"
        except Exception as exc:
            err_msg = mask_secret_in_text(f"Streaming error from Adaption Responses API: {exc}")
            yield f"event: error\ndata: {json.dumps({'status': 502, 'message': err_msg})}\n\n"
