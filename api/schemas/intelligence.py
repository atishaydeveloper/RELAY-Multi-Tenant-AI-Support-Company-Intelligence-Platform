from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class IntelligenceChatHistoryItem(BaseModel):
    role: str
    content: str


class IntelligenceChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    history: list[IntelligenceChatHistoryItem] = Field(default_factory=list)


class ToolCallTraceItem(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    error: str | None = None


class CitedRequestItem(BaseModel):
    request_id: str
    conversation_id: str | None = None
    summary: str = ""
    severity: str | None = None
    escalation: bool | None = None
    created_day: str | None = None


class IntelligenceChatResponse(BaseModel):
    answer: str
    tool_trace: list[ToolCallTraceItem] = Field(default_factory=list)
    cited_requests: list[CitedRequestItem] = Field(default_factory=list)
    graph_stats: dict[str, Any] = Field(default_factory=dict)


class KbDraftRequest(BaseModel):
    issue_slug: str = Field(min_length=1, max_length=128)
    gap_slug: str | None = Field(default=None, max_length=128)
    extra_context: str | None = Field(default=None, max_length=1000)


class KbDraftResponse(BaseModel):
    issue_slug: str
    gap_slug: str | None = None
    title: str
    markdown: str
    evidence_count: int = 0


class IntelligenceSyncRequest(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)
    rebuild: bool = False
    reextract: bool = False


class IntelligenceSyncResponse(BaseModel):
    company_id: str
    processed: int
    succeeded: int
    failed: int
    rebuilt: bool = False
    job_counts: dict[str, Any] = Field(default_factory=dict)
    graph_stats: dict[str, Any] = Field(default_factory=dict)


class IntelligenceOverviewResponse(BaseModel):
    company_id: str
    graph_stats: dict[str, Any] = Field(default_factory=dict)
    job_counts: dict[str, Any] = Field(default_factory=dict)
    top_issues: list[dict[str, Any]] = Field(default_factory=list)
    feature_friction: list[dict[str, Any]] = Field(default_factory=list)
    knowledge_gaps: list[dict[str, Any]] = Field(default_factory=list)
    user_info_gaps: list[dict[str, Any]] = Field(default_factory=list)
    kb_audit: list[dict[str, Any]] = Field(default_factory=list)


class IntelligenceSubgraphResponse(BaseModel):
    company_id: str
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
