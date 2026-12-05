"""Domain models and API schemas for Project Echo."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field


class SourceType(str, Enum):
    MEETING = "meeting"
    EMAIL = "email"
    DOCUMENT = "document"
    RFC_ADR = "rfc_adr"
    CHAT = "chat"
    REPORT = "report"


class SensitivityLevel(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    TEAM_RESTRICTED = "team_restricted"
    CONFIDENTIAL = "confidential"


class UserRole(str, Enum):
    ENGINEERING_LEAD = "engineering_lead"
    DATA_ARCHITECT = "data_architect"
    PRODUCT_MANAGER = "product_manager"
    SECURITY_OFFICER = "security_officer"
    EXECUTIVE = "executive"
    NEW_HIRE = "new_hire"


class RoleProfile(BaseModel):
    role: UserRole
    label: str
    team: str
    clearance: list[SensitivityLevel]
    focus_keywords: list[str]
    description: str


ROLE_PROFILES: dict[UserRole, RoleProfile] = {
    UserRole.ENGINEERING_LEAD: RoleProfile(
        role=UserRole.ENGINEERING_LEAD,
        label="Engineering Lead (Platform)",
        team="Platform",
        clearance=[
            SensitivityLevel.PUBLIC,
            SensitivityLevel.INTERNAL,
            SensitivityLevel.TEAM_RESTRICTED,
        ],
        focus_keywords=["architecture", "api", "latency", "database", "auth", "rfc", "migration", "cache", "sla"],
        description="Sees public, internal, and Platform team-restricted technical records; prioritizes architecture & trade-offs.",
    ),
    UserRole.DATA_ARCHITECT: RoleProfile(
        role=UserRole.DATA_ARCHITECT,
        label="Data Architect (Data)",
        team="Data",
        clearance=[
            SensitivityLevel.PUBLIC,
            SensitivityLevel.INTERNAL,
            SensitivityLevel.TEAM_RESTRICTED,
        ],
        focus_keywords=["pipeline", "clickhouse", "postgres", "analytics", "etl", "warehouse", "cache", "schema"],
        description="Sees public, internal, and Data team-restricted records; prioritizes data pipelines, storage, & analytics.",
    ),
    UserRole.PRODUCT_MANAGER: RoleProfile(
        role=UserRole.PRODUCT_MANAGER,
        label="Product Manager (Product)",
        team="Product",
        clearance=[
            SensitivityLevel.PUBLIC,
            SensitivityLevel.INTERNAL,
            SensitivityLevel.TEAM_RESTRICTED,
        ],
        focus_keywords=["launch", "roadmap", "customer", "deadline", "milestone", "scope", "enterprise", "pricing"],
        description="Sees public, internal, and Product team-restricted records; prioritizes milestones, scope, & customer impact.",
    ),
    UserRole.SECURITY_OFFICER: RoleProfile(
        role=UserRole.SECURITY_OFFICER,
        label="Security & Compliance Officer",
        team="Security",
        clearance=[
            SensitivityLevel.PUBLIC,
            SensitivityLevel.INTERNAL,
            SensitivityLevel.TEAM_RESTRICTED,
            SensitivityLevel.CONFIDENTIAL,
        ],
        focus_keywords=["security", "soc2", "auth", "jwt", "incident", "compliance", "audit", "encryption", "pii"],
        description="Full clearance across Security & Confidential incident/compliance records.",
    ),
    UserRole.EXECUTIVE: RoleProfile(
        role=UserRole.EXECUTIVE,
        label="VP / Executive",
        team="Executive",
        clearance=[
            SensitivityLevel.PUBLIC,
            SensitivityLevel.INTERNAL,
            SensitivityLevel.TEAM_RESTRICTED,
            SensitivityLevel.CONFIDENTIAL,
        ],
        focus_keywords=["budget", "strategy", "launch", "risk", "executive", "board", "headcount", "roi"],
        description="Full organizational clearance across all teams and confidential executive memos.",
    ),
    UserRole.NEW_HIRE: RoleProfile(
        role=UserRole.NEW_HIRE,
        label="New Hire (Onboarding)",
        team="All",
        clearance=[SensitivityLevel.PUBLIC, SensitivityLevel.INTERNAL],
        focus_keywords=["onboarding", "overview", "architecture", "glossary", "guide", "setup", "why"],
        description="Restricted to public and internal knowledge; receives newcomer-friendly context and warns on stale onboarding docs.",
    ),
}


class DocumentInput(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    content: str = Field(..., min_length=10)
    source_type: SourceType = SourceType.DOCUMENT
    author: str = Field(default="Unknown")
    participants: list[str] = Field(default_factory=list)
    team: str = Field(default="All")
    timestamp: str = Field(..., description="ISO date or datetime, e.g. 2026-11-20")
    sensitivity: SensitivityLevel = SensitivityLevel.INTERNAL
    tags: list[str] = Field(default_factory=list)


class DocumentRecord(DocumentInput):
    id: str
    summary: str = ""
    created_at: str = ""


class GraphNode(BaseModel):
    id: str
    label: str
    node_type: Literal["person", "team", "project", "decision", "technology", "document", "event"]
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    relation: str
    weight: float = 1.0
    doc_id: str | None = None
    timestamp: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class ClaimRecord(BaseModel):
    id: str
    subject: str
    predicate: str
    value: str
    statement: str
    status: Literal["active", "superseded", "contested"] = "active"
    valid_from: str
    valid_to: str | None = None
    superseded_by: str | None = None
    doc_id: str
    doc_title: str
    author: str
    team: str
    sensitivity: SensitivityLevel
    confidence: float = 0.85


class AlternativeOption(BaseModel):
    option: str
    reason_rejected: str


class DecisionRecord(BaseModel):
    id: str
    title: str
    summary: str
    rationale: str
    alternatives: list[AlternativeOption] = Field(default_factory=list)
    tradeoffs: str = ""
    owner: str
    approvers: list[str] = Field(default_factory=list)
    project: str
    team: str
    timestamp: str
    status: Literal["accepted", "superseded", "contested"] = "accepted"
    superseded_by: str | None = None
    source_doc_id: str
    source_doc_title: str
    sensitivity: SensitivityLevel
    impacted_entities: list[str] = Field(default_factory=list)


class ConflictRecord(BaseModel):
    id: str
    subject: str
    predicate: str
    severity: Literal["high", "medium", "low"]
    description: str
    claim_a_id: str
    claim_b_id: str
    claim_a: ClaimRecord | None = None
    claim_b: ClaimRecord | None = None
    status: Literal["open", "resolved_superseded", "resolved_contextual"] = "open"
    resolution_note: str | None = None
    detected_at: str


class DiscoveryInsight(BaseModel):
    id: str
    category: Literal["overlap", "stale_doc", "bus_factor", "cross_team_risk", "knowledge_bridge"]
    severity: Literal["high", "medium", "low"]
    title: str
    description: str
    recommendation: str
    related_entities: list[str] = Field(default_factory=list)
    related_doc_ids: list[str] = Field(default_factory=list)


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=2)
    role: UserRole = UserRole.ENGINEERING_LEAD
    include_superseded: bool = True


class Citation(BaseModel):
    doc_id: str
    title: str
    source_type: SourceType
    author: str
    team: str
    timestamp: str
    sensitivity: SensitivityLevel
    score: float
    excerpt: str


class QueryResponse(BaseModel):
    answer: str
    engine_used: str
    role: RoleProfile
    citations: list[Citation]
    related_decisions: list[DecisionRecord]
    related_conflicts: list[ConflictRecord]
    evolution_notes: list[ClaimRecord]
    graph_context: dict[str, Any]
    causal_paths: list[str] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)
    evaluation: dict[str, Any] = Field(default_factory=dict)
    redacted_count: int = 0


class ForgottenDiscoveryRequest(BaseModel):
    issue: str = Field(..., min_length=4)
    current_project: str = Field(default="Project Atlas")
    role: UserRole = UserRole.ENGINEERING_LEAD


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=6000)
    conversation_id: str | None = None
    role: UserRole = UserRole.ENGINEERING_LEAD
    include_superseded: bool = True
    use_memory_context: bool = True


class LibraryDocumentUpdate(BaseModel):
    display_title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    category: str | None = Field(default=None, min_length=1, max_length=60)
    tags: list[str] | None = None
    visibility: Literal["private", "shared"] | None = None
    role: UserRole = UserRole.ENGINEERING_LEAD


class CategoryCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=48)
    role: UserRole = UserRole.ENGINEERING_LEAD


class DocumentChatRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=4000)
    document_id: str | None = None
    conversation_id: str | None = None
    role: UserRole = UserRole.ENGINEERING_LEAD


class ResolveConflictRequest(BaseModel):
    resolution: Literal["supersede_older", "supersede_a", "supersede_b", "contextual"]
    note: str = ""


class ActionItemRecord(BaseModel):
    id: str
    task: str
    owner: str
    team: str
    priority: Literal["high", "medium", "low"] = "medium"
    status: Literal["open", "done"] = "open"
    due_date: str = ""
    project: str = ""
    source_doc_id: str
    source_doc_title: str
    timestamp: str
    sensitivity: SensitivityLevel


class ActionStatusUpdate(BaseModel):
    status: Literal["open", "done"]


class BriefingResponse(BaseModel):
    role: RoleProfile
    engine_used: str
    briefing_markdown: str
    open_actions: list[ActionItemRecord]
    open_conflicts_count: int
    top_decisions: list[DecisionRecord]
    redacted_count: int = 0


class LLMConfigRequest(BaseModel):
    provider: Literal["auto", "adaption", "gemini", "openai", "offline"] = "auto"
    adaption_api_key: str | None = None
    adaption_model: str = "deepseek-v4-flash"
    adaption_base_url: str = "https://api.prod.adaptionlabs.ai/api/v1"
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    openai_model: str = "gpt-4o-mini"
