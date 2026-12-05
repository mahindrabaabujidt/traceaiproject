"""FastAPI application server for Project Echo."""

from __future__ import annotations

import os
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .adaption_chat import AdaptionAPIError, AdaptionChatService
from .doc_library import (
    DocumentLibraryService,
    DocumentSecurityError,
    SUPPORTED_EXTENSIONS,
    get_max_upload_bytes,
)
from .intelligence import OrganizationalIntelligence
from .llm import HybridLLMClient
from .models import (
    ActionStatusUpdate,
    CategoryCreateRequest,
    ChatRequest,
    DocumentChatRequest,
    DocumentInput,
    ForgottenDiscoveryRequest,
    LLMConfigRequest,
    LibraryDocumentUpdate,
    QueryRequest,
    ROLE_PROFILES,
    ResolveConflictRequest,
    UserRole,
)
from .search import HybridRetriever
from .seed_data import seed_organization_memory
from .store import MemoryStore


BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def _default_data_dir() -> Path:
    """Use writable temp storage on read-only serverless runtimes such as Vercel."""
    custom = os.getenv("ECHO_DATA_DIR", "").strip()
    if custom:
        return Path(custom)
    if os.getenv("VERCEL") or os.getenv("VERCEL_ENV") or not os.access(BASE_DIR, os.W_OK):
        return Path(tempfile.gettempdir()) / "trace_echo"
    return BASE_DIR


DB_PATH = Path(os.getenv("ECHO_DB_PATH") or (_default_data_dir() / "echo_memory.db"))


def _resolve_user_id(request: Request, role: UserRole) -> str:
    hdr = request.headers.get("X-Echo-User")
    if hdr is not None:
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "", hdr.strip())
        if not cleaned or cleaned.lower() in ("anonymous", "null", "none"):
            raise HTTPException(status_code=401, detail="Authentication required: invalid X-Echo-User identity.")
        return cleaned
    return role.value


def create_app(db_path: str | Path = DB_PATH, storage_dir: str | Path | None = None) -> FastAPI:
    app = FastAPI(
        title="TRACE — AI Organizational Memory System",
        version="0.1.0",
        description="TRACE (Trace Organiser Memory): centralized, role-aware organizational memory with Knowledge Graph, Memory Evolution, Conflict Detection, Decision Intelligence, and TRACE Knowledge Library.",
    )

    store = MemoryStore(db_path=db_path)
    llm = HybridLLMClient()
    intelligence = OrganizationalIntelligence(store=store, llm=llm)
    retriever = HybridRetriever(store=store, llm=llm)
    chat_service = AdaptionChatService(store=store, retriever=retriever)
    resolved_storage = Path(storage_dir) if storage_dir else Path(db_path).resolve().parent / "storage" / "uploads"
    library = DocumentLibraryService(store=store, storage_dir=resolved_storage)

    seed_organization_memory(intelligence, force=False)

    app.state.store = store
    app.state.llm = llm
    app.state.intelligence = intelligence
    app.state.retriever = retriever
    app.state.chat_service = chat_service
    app.state.library = library

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def no_cache_ui_assets(request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.get("/", include_in_schema=False)
    def serve_ui() -> FileResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="UI assets not found")
        return FileResponse(str(index_file))

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "documents": store.document_count(),
            "llm": llm.status(),
        }

    @app.get("/api/roles")
    def list_roles() -> list[dict[str, Any]]:
        return [p.model_dump() for p in ROLE_PROFILES.values()]

    @app.get("/api/overview")
    def overview(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        docs, redacted_docs = store.list_documents(role)
        decisions, redacted_decs = store.list_decisions(role)
        claims, _ = store.list_claims(role)
        conflicts, redacted_confs = store.list_conflicts(role)
        nodes, edges, _ = store.get_graph(role)
        discoveries = intelligence.discover_insights(role)
        actions, _ = store.list_action_items(role)

        open_conflicts = [c for c in conflicts if c.status == "open"]
        superseded_claims = [c for c in claims if c.status == "superseded"]
        open_actions = [a for a in actions if a.status == "open"]

        return {
            "role": ROLE_PROFILES[role].model_dump(),
            "metrics": {
                "documents_visible": len(docs),
                "documents_redacted": redacted_docs,
                "graph_nodes": len(nodes),
                "graph_edges": len(edges),
                "decisions_count": len(decisions),
                "decisions_redacted": redacted_decs,
                "claims_active": len([c for c in claims if c.status == "active"]),
                "claims_superseded": len(superseded_claims),
                "open_conflicts": len(open_conflicts),
                "conflicts_redacted": redacted_confs,
                "discoveries_count": len(discoveries),
                "open_actions": len(open_actions),
            },
            "memory_health": intelligence.compute_memory_health(role),
            "llm": llm.status(),
        }

    @app.get("/api/documents")
    def get_documents(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        docs, redacted = store.list_documents(role)
        return {
            "documents": [d.model_dump() for d in docs],
            "redacted_count": redacted,
        }

    @app.post("/api/documents")
    def ingest_document(payload: DocumentInput) -> dict[str, Any]:
        result = intelligence.ingest_document(payload, allow_llm_extract=True)
        return {
            "document": result["document"].model_dump(),
            "entities_extracted": result["entities_extracted"],
            "claims_extracted": [c.model_dump() for c in result["claims_extracted"]],
            "decision_extracted": result["decision_extracted"].model_dump()
            if result["decision_extracted"]
            else None,
            "actions_extracted": [a.model_dump() for a in result["actions_extracted"]],
            "evolution_events": result["evolution_events"],
            "conflicts_detected": [cf.model_dump() for cf in result["conflicts_detected"]],
        }

    @app.post("/api/query")
    def query_memory(payload: QueryRequest) -> dict[str, Any]:
        resp = retriever.query(
            question=payload.question,
            role=payload.role,
            include_superseded=payload.include_superseded,
        )
        return resp.model_dump()

    @app.get("/api/chat/config")
    def get_chat_config() -> dict[str, Any]:
        return chat_service.config_status(llm_client=llm)

    @app.get("/api/conversations")
    def list_conversations(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        return {"conversations": store.list_conversations(role=role)}

    @app.get("/api/conversations/{conversation_id}")
    def get_conversation_detail(conversation_id: str) -> dict[str, Any]:
        conv = store.get_conversation(conversation_id)
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return {
            "conversation": conv,
            "messages": store.list_chat_messages(conversation_id),
        }

    @app.delete("/api/conversations/{conversation_id}")
    def delete_conversation(conversation_id: str) -> dict[str, Any]:
        deleted = store.delete_conversation(conversation_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return {"deleted": True, "conversation_id": conversation_id}

    @app.post("/api/chat")
    def chat_with_adaption(payload: ChatRequest) -> dict[str, Any]:
        try:
            return chat_service.send_chat(
                message=payload.message,
                conversation_id=payload.conversation_id,
                role=payload.role,
                include_superseded=payload.include_superseded,
                use_memory_context=payload.use_memory_context,
                llm_client=llm,
            )
        except AdaptionAPIError as exc:
            status = exc.status_code if 400 <= exc.status_code < 600 else 502
            raise HTTPException(status_code=status, detail=exc.message) from exc

    @app.post("/api/chat/stream")
    def stream_chat_with_adaption(payload: ChatRequest) -> StreamingResponse:
        return StreamingResponse(
            chat_service.stream_chat(
                message=payload.message,
                conversation_id=payload.conversation_id,
                role=payload.role,
                include_superseded=payload.include_superseded,
                use_memory_context=payload.use_memory_context,
                llm_client=llm,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/graph")
    def get_graph(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        nodes, edges, redacted = store.get_graph(role)
        return {
            "nodes": [n.model_dump() for n in nodes],
            "edges": [e.model_dump() for e in edges],
            "redacted_count": redacted,
        }

    @app.get("/api/graph/neighbors/{node_id:path}")
    def get_graph_neighbors(
        node_id: str,
        hops: int = Query(default=1, ge=1, le=3),
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
    ) -> dict[str, Any]:
        sub = store.get_neighbors(node_id=node_id, hops=hops, role=role)
        if not sub["center"]:
            raise HTTPException(status_code=404, detail="Node not found or restricted for your role")
        return {
            "center": sub["center"].model_dump(),
            "nodes": [n.model_dump() for n in sub["nodes"]],
            "edges": [e.model_dump() for e in sub["edges"]],
        }

    @app.get("/api/decisions")
    def get_decisions(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        decisions, redacted = store.list_decisions(role)
        return {
            "decisions": [d.model_dump() for d in decisions],
            "redacted_count": redacted,
        }

    @app.get("/api/evolution")
    def get_evolution(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        claims, redacted = store.list_claims(role)
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in claims:
            key = f"{c.subject} :: {c.predicate}"
            grouped[key].append(c.model_dump())

        tracks = []
        for topic, items in grouped.items():
            items.sort(key=lambda x: x["valid_from"])
            has_evolution = len(items) > 1 or any(i["status"] == "superseded" for i in items)
            tracks.append(
                {
                    "topic": topic,
                    "subject": items[0]["subject"],
                    "predicate": items[0]["predicate"],
                    "has_evolution": has_evolution,
                    "versions": items,
                }
            )
        tracks.sort(key=lambda t: (not t["has_evolution"], -len(t["versions"]), t["topic"]))
        return {
            "tracks": tracks,
            "timeline": sorted([c.model_dump() for c in claims], key=lambda x: x["valid_from"], reverse=True),
            "redacted_count": redacted,
        }

    @app.get("/api/conflicts")
    def get_conflicts(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        conflicts, redacted = store.list_conflicts(role)
        return {
            "conflicts": [c.model_dump() for c in conflicts],
            "redacted_count": redacted,
        }

    @app.post("/api/conflicts/{conflict_id}/resolve")
    def resolve_conflict(conflict_id: str, payload: ResolveConflictRequest) -> dict[str, Any]:
        updated = intelligence.resolve_conflict(
            conflict_id=conflict_id,
            resolution=payload.resolution,
            note=payload.note,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Conflict not found")
        return {"conflict": updated.model_dump()}

    @app.get("/api/discoveries")
    def get_discoveries(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        insights = intelligence.discover_insights(role)
        return {"discoveries": [i.model_dump() for i in insights]}

    @app.post("/api/discoveries/forgotten")
    def forgotten_discovery(payload: ForgottenDiscoveryRequest) -> dict[str, Any]:
        return intelligence.rediscover_forgotten_solution(
            issue=payload.issue,
            current_project=payload.current_project,
            role=payload.role,
            retriever=retriever,
        )

    @app.get("/api/analytics")
    def get_analytics(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        return intelligence.compute_knowledge_analytics(role)

    @app.get("/api/evaluate")
    def run_evaluation(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        return intelligence.run_evaluation_suite(retriever=retriever, role=role)

    @app.get("/api/actions")
    def get_actions(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        items, redacted = store.list_action_items(role)
        return {
            "actions": [a.model_dump() for a in items],
            "redacted_count": redacted,
        }

    @app.post("/api/actions/{action_id}/status")
    def update_action_status(action_id: str, payload: ActionStatusUpdate) -> dict[str, Any]:
        updated = store.update_action_status(action_id=action_id, status=payload.status)
        if not updated:
            raise HTTPException(status_code=404, detail="Action item not found")
        return {"action": updated.model_dump()}

    @app.get("/api/briefing")
    def get_briefing(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> dict[str, Any]:
        return intelligence.generate_briefing(role).model_dump()

    @app.get("/api/audit")
    def get_audit(limit: int = Query(default=30, ge=1, le=200)) -> dict[str, Any]:
        return {"logs": store.list_audit_logs(limit=limit)}

    @app.get("/api/llm/status")
    def get_llm_status() -> dict[str, Any]:
        return llm.status()

    @app.get("/api/llm/adaption/models")
    def get_adaption_models() -> dict[str, Any]:
        return llm.list_adaption_models()

    @app.post("/api/llm/test")
    def test_llm_connection() -> dict[str, Any]:
        return llm.test_connection()

    @app.get("/api/export")
    def export_report(role: UserRole = Query(default=UserRole.ENGINEERING_LEAD)) -> PlainTextResponse:
        md = intelligence.export_memory_report(role)
        return PlainTextResponse(
            content=md,
            headers={"Content-Disposition": f'attachment; filename="trace-{role.value}-report.md"'},
        )

    @app.post("/api/llm/configure")
    def configure_llm(payload: LLMConfigRequest) -> dict[str, Any]:
        return llm.configure(
            provider=payload.provider,
            adaption_api_key=payload.adaption_api_key,
            adaption_model=payload.adaption_model,
            adaption_base_url=payload.adaption_base_url,
            gemini_api_key=payload.gemini_api_key,
            openai_api_key=payload.openai_api_key,
            gemini_model=payload.gemini_model,
            openai_model=payload.openai_model,
        )

    @app.post("/api/reset")
    def reset_demo_data() -> dict[str, Any]:
        count = seed_organization_memory(intelligence, force=True)
        return {"status": "reset", "seeded_documents": count}

    # --- Document Library & Real File Processing Endpoints ---
    @app.get("/api/library/overview")
    def library_overview(
        request: Request,
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
    ) -> dict[str, Any]:
        user_id = _resolve_user_id(request, role)
        return {
            "user_id": user_id,
            "overview": store.get_library_overview(user_id),
            "categories": store.list_categories(user_id),
            "supported_extensions": sorted(SUPPORTED_EXTENSIONS),
            "max_upload_bytes": get_max_upload_bytes(),
        }

    @app.get("/api/library/documents")
    def library_list_documents(
        request: Request,
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
        search: str = Query(default=""),
        category: str = Query(default="all"),
        file_type: str = Query(default="all"),
        status: str = Query(default="all"),
        sort_by: str = Query(default="upload_desc"),
    ) -> dict[str, Any]:
        user_id = _resolve_user_id(request, role)
        docs = library.list_documents(
            owner_id=user_id,
            search=search,
            category=category,
            file_type=file_type,
            status=status,
            sort_by=sort_by,
        )
        return {
            "user_id": user_id,
            "documents": docs,
            "overview": store.get_library_overview(user_id),
        }

    @app.post("/api/library/upload")
    async def library_upload_documents(
        request: Request,
        files: list[UploadFile] = File(...),
        role: UserRole = Form(default=UserRole.ENGINEERING_LEAD),
        category: str = Form(default="Other"),
        tags: str = Form(default=""),
        description: str = Form(default=""),
        display_title: str = Form(default=""),
        visibility: str = Form(default="private"),
        allow_duplicate: bool = Form(default=False),
    ) -> JSONResponse:
        user_id = _resolve_user_id(request, role)
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        results: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        for idx, up_file in enumerate(files):
            raw_bytes = await up_file.read()
            title_override = display_title if len(files) == 1 and display_title.strip() else ""
            try:
                doc = library.upload_and_process(
                    filename=up_file.filename or f"upload_{idx}.txt",
                    content_type=up_file.content_type,
                    data=raw_bytes,
                    owner_id=user_id,
                    display_title=title_override,
                    category=category,
                    tags=tag_list,
                    description=description,
                    visibility=visibility,
                    allow_duplicate=allow_duplicate,
                )
                results.append(doc)
            except DocumentSecurityError as exc:
                errors.append(
                    {
                        "filename": up_file.filename,
                        "status_code": exc.status_code,
                        "message": exc.message,
                        **exc.extra,
                    }
                )

        if len(files) == 1 and errors and not results:
            err = errors[0]
            return JSONResponse(status_code=err["status_code"], content={"detail": err["message"], **err})

        return JSONResponse(
            status_code=200 if results else 400,
            content={
                "uploaded": results,
                "errors": errors,
                "overview": store.get_library_overview(user_id),
            },
        )

    @app.get("/api/library/documents/{doc_id}")
    def library_get_document(
        doc_id: str,
        request: Request,
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
    ) -> dict[str, Any]:
        user_id = _resolve_user_id(request, role)
        try:
            return library.get_document_detail(doc_id, user_id)
        except DocumentSecurityError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.patch("/api/library/documents/{doc_id}")
    def library_update_document(
        doc_id: str,
        payload: LibraryDocumentUpdate,
        request: Request,
    ) -> dict[str, Any]:
        user_id = _resolve_user_id(request, payload.role)
        updates = payload.model_dump(exclude={"role"}, exclude_none=True)
        try:
            updated = library.update_metadata(doc_id, user_id, updates)
            return {"document": updated}
        except DocumentSecurityError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.post("/api/library/documents/{doc_id}/retry")
    def library_retry_processing(
        doc_id: str,
        request: Request,
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
    ) -> dict[str, Any]:
        user_id = _resolve_user_id(request, role)
        try:
            doc = library.process_document(doc_id, user_id)
            return {"document": doc}
        except DocumentSecurityError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.get("/api/library/documents/{doc_id}/download")
    def library_download_document(
        doc_id: str,
        request: Request,
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
    ) -> FileResponse:
        user_id = _resolve_user_id(request, role)
        try:
            path, orig_name, mime = library.get_download_info(doc_id, user_id)
            return FileResponse(
                path=str(path),
                filename=orig_name,
                media_type=mime or "application/octet-stream",
            )
        except DocumentSecurityError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.get("/api/library/documents/{doc_id}/preview")
    def library_preview_document(
        doc_id: str,
        request: Request,
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
    ) -> Any:
        user_id = _resolve_user_id(request, role)
        try:
            path, orig_name, mime = library.get_download_info(doc_id, user_id)
            ext = path.suffix.lower().lstrip(".")
            if ext == "pdf":
                return FileResponse(
                    path=str(path),
                    media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{orig_name}"'},
                )
            detail = library.get_document_detail(doc_id, user_id)
            return {
                "document": detail["document"],
                "preview_text": detail["document"].get("preview_text", ""),
                "chunks": detail["chunks"],
            }
        except DocumentSecurityError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.delete("/api/library/documents/{doc_id}")
    def library_delete_document(
        doc_id: str,
        request: Request,
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
    ) -> dict[str, Any]:
        user_id = _resolve_user_id(request, role)
        try:
            return library.delete_document(doc_id, user_id)
        except DocumentSecurityError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @app.get("/api/library/categories")
    def library_list_categories(
        request: Request,
        role: UserRole = Query(default=UserRole.ENGINEERING_LEAD),
    ) -> dict[str, Any]:
        user_id = _resolve_user_id(request, role)
        return {"categories": store.list_categories(user_id)}

    @app.post("/api/library/categories")
    def library_create_category(payload: CategoryCreateRequest, request: Request) -> dict[str, Any]:
        user_id = _resolve_user_id(request, payload.role)
        return {"category": store.create_category(payload.name, user_id)}

    @app.post("/api/library/chat")
    def library_ai_chat(payload: DocumentChatRequest, request: Request) -> dict[str, Any]:
        user_id = _resolve_user_id(request, payload.role)
        try:
            return library.ask_documents(
                question=payload.question,
                user_id=user_id,
                role=payload.role,
                document_id=payload.document_id,
                conversation_id=payload.conversation_id,
            )
        except DocumentSecurityError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return app


app = create_app()
