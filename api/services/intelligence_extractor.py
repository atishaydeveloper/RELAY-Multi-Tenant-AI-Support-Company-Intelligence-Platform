"""
Async Subgraph Extraction & Projection Service (Schema v1.1).

Turns completed/escalated Relay customer requests into normalized Support
Intelligence subgraphs, stores the raw `{nodes, edges}` JSON in PostgreSQL
(`public.support_intelligence_subgraphs`), and projects them with cross-links
into the tenant's isolated RelateDB `.rl` file via `TenantRelateActorPool`.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from psycopg.types.json import Jsonb

from customer_support.api.services.cypher_primitives import SCHEMA_DOC
from customer_support.api.services.diagnostics_service import _extract_evidence_records
from customer_support.api.services.graph_engine import TenantRelateActorPool

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {"completed", "escalated"}

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_SLUG_RE = re.compile(r"[^a-z0-9]+")

_GENERIC_FEATURE_SLUGS = {
    "",
    "general",
    "general-inquiry",
    "general_inquiry",
    "none",
    "n-a",
    "na",
    "unknown",
    "other",
}

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="si-projector")
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_REQUESTS: set[str] = set()


def is_intelligence_enabled() -> bool:
    return os.getenv("SUPPORT_INTELLIGENCE_ENABLED", "true").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def anonymize_customer_id(user_id: str | None) -> str:
    raw = str(user_id or "anonymous").strip() or "anonymous"
    if raw.startswith("cust_") and len(raw) == 17:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"cust_{digest}"


def scrub_pii(text: Any) -> str:
    if text is None:
        return ""
    s = str(text)
    s = _EMAIL_RE.sub("[REDACTED_EMAIL]", s)
    s = _BEARER_RE.sub("Bearer [REDACTED_TOKEN]", s)
    return s


def slugify(value: str | None, *, fallback: str = "item") -> str:
    cleaned = _SLUG_RE.sub("-", str(value or "").strip().lower()).strip("-")
    return cleaned[:64] or fallback


def _get_llm_model() -> str:
    return os.getenv("LLM_MODEL", "gpt-5-mini-1")


def _get_default_llm_client() -> Any:
    from customer_support.llm import openai_client

    return openai_client


def _parse_json_response(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        return {}
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}
        return {}


def _iso_parts(ts: Any) -> tuple[str, str, str]:
    dt: datetime.datetime | None = None
    if isinstance(ts, datetime.datetime):
        dt = ts
    elif isinstance(ts, str) and ts.strip():
        try:
            dt = datetime.datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
        except Exception:
            dt = None
    if dt is None:
        dt = datetime.datetime.now(datetime.timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    iso = dt.astimezone(datetime.timezone.utc).isoformat()
    day = dt.strftime("%Y-%m-%d")
    iso_year, iso_week, _ = dt.isocalendar()
    week = f"{iso_year}-W{iso_week:02d}"
    return iso, day, week


def _severity_label(severity: Any, *, escalation: bool) -> str:
    if isinstance(severity, str) and severity.strip().lower() in {"low", "medium", "high", "critical"}:
        return severity.strip().lower()
    if isinstance(severity, (int, float)):
        if severity >= 5:
            return "critical"
        if severity >= 4:
            return "high"
        if severity >= 3:
            return "medium"
        return "low"
    return "high" if escalation else "medium"


def _strip_embeddings_for_pg(subgraph: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of subgraph without raw float vectors so PostgreSQL stays lean."""
    clean_nodes = []
    for node in subgraph.get("nodes") or []:
        node_copy = dict(node)
        props = dict(node_copy.get("properties") or {})
        props.pop("embedding", None)
        node_copy["properties"] = props
        clean_nodes.append(node_copy)
    return {
        "company_id": subgraph.get("company_id"),
        "request_id": subgraph.get("request_id"),
        "conversation_id": subgraph.get("conversation_id"),
        "nodes": clean_nodes,
        "edges": list(subgraph.get("edges") or []),
    }


def _build_extraction_prompt(
    *,
    company_id: str,
    company_name: str,
    conversation_lines: list[str],
    diagnostics: dict[str, Any],
    candidates: dict[str, Any],
) -> tuple[str, str]:
    system_prompt = (
        "You are a precision Support Intelligence Knowledge Graph Extractor for a customer support platform.\n"
        f"Schema context:\n{SCHEMA_DOC}\n\n"
        "Your job is to extract structured entities from ONE customer support request into strict JSON.\n"
        "Normalization rules:\n"
        "1. Reuse an existing candidate `slug` whenever the meaning matches an existing Issue, Feature, KnowledgeGap, UserInfoGap, Resolution, or Feedback node.\n"
        "2. Only create a Feature if a concrete product module, workflow, billing/account mechanism, or surface was involved. NEVER create a generic 'General Inquiry' or 'general-inquiry' Feature.\n"
        "3. STRICTLY separate `kb_gaps` vs `user_info_gaps`:\n"
        "   - `kb_gaps` (KnowledgeGap): ONLY gaps in the company's Knowledge Base documentation or playbooks (e.g. missing troubleshooting guide, ambiguous refund rule, outdated doc, missing error code docs). Used to tell admins where to update the KB.\n"
        "     NEVER put missing customer inputs (like browser version, timestamps, MFA status, account email, HTTP response codes the customer couldn't share) into `kb_gaps`! Output `[]` if KB docs were sufficient or not applicable.\n"
        "   - `user_info_gaps` (UserInfoGap): ONLY gaps from how the customer replied (or failed to answer) the assistant's clarifying/troubleshooting questions (e.g. customer didn't know browser version/timestamps, vague reply, skipped follow-up, no screenshot/logs). Used to analyze user reply patterns to agent questions.\n"
        "4. Never output raw customer emails, names, or secrets — refer to users generically as 'customer'.\n"
        "5. Return ONLY valid JSON with these top-level keys:\n"
        "   - summary: concise 1-2 sentence summary of the request outcome and root cause\n"
        "   - issues: [{slug, title, category, issue_type, owner_team, description, status, confidence, evidence}]\n"
        "     where category is one of ['bug','how_to','billing','account_access','feature_request','policy','other'],\n"
        "     issue_type is one of ['product_defect','ux_confusion','doc_gap','policy_friction','user_error','service_outage','other'],\n"
        "     and status is 'open' or 'resolved'\n"
        "   - features: [{slug, name, area, flow_stage, owner_team, description, confidence, evidence}]\n"
        "   - kb_gaps: [{slug, description, gap_type, confidence}]\n"
        "     where gap_type is STRICTLY one of ['missing_doc','ambiguous_doc','outdated_doc','escalated_without_kb']\n"
        "   - user_info_gaps: [{slug, description, gap_category, reply_pattern, reply_quality, confidence}]\n"
        "     where gap_category is one of ['unanswered_followup','missing_troubleshooting_detail','missing_screenshot_or_logs','vague_response','skipped_question'],\n"
        "     reply_pattern is one of ['unresponsive','partial_reply','refused_or_unable','unclear_reply','off_topic'],\n"
        "     and reply_quality is one of ['partial','vague','missing']\n"
        "   - resolution: {slug, summary, actor_type, outcome, resolution_confirmed} or null\n"
        "     where actor_type is 'ai_assistant' or 'human_escalation'\n"
        "   - feedback: [{slug, kind, summary, confidence, evidence}]\n"
        "     where kind is 'praise'|'complaint'|'feature_request'|'confusion'|'churn_risk'\n"
        "   - issue_affects_feature: [{issue_slug, feature_slug, confidence, status}]\n"
    )

    kb_evidence_summary = [
        {
            "document_title": str(ev.get("document_title") or ""),
            "section": str(ev.get("section") or ""),
            "relevance": ev.get("relevance"),
            "applicability": ev.get("applicability"),
            "validation_status": ev.get("validation_status"),
        }
        for ev in (diagnostics.get("evidence") or [])
        if isinstance(ev, dict)
    ]

    user_payload = {
        "company_id": company_id,
        "company_name": company_name,
        "transcript": conversation_lines[-20:],
        "diagnostics": {
            "intent": diagnostics.get("intent"),
            "status": diagnostics.get("status"),
            "severity": diagnostics.get("severity"),
            "action": diagnostics.get("action"),
            "resolution_status": diagnostics.get("resolution_status"),
            "customer_satisfaction": diagnostics.get("customer_satisfaction"),
            "escalation": diagnostics.get("escalation"),
            "customer_effort": diagnostics.get("customer_effort"),
            "reasoning": scrub_pii(diagnostics.get("reasoning") or ""),
            "customer_diagnostic_gaps": [scrub_pii(g) for g in (diagnostics.get("gaps") or [])],
            "collected_information": [scrub_pii(x) for x in (diagnostics.get("collected_information") or [])],
            "unavailable_information": [scrub_pii(x) for x in (diagnostics.get("unavailable_information") or [])],
            "kb_evidence_retrieved": kb_evidence_summary,
        },
        "existing_graph_candidates": {
            "issues": [{"slug": i.get("slug"), "title": i.get("title")} for i in (candidates.get("issues") or [])],
            "features": [{"slug": f.get("slug"), "name": f.get("name")} for f in (candidates.get("features") or [])],
            "kb_gaps": [{"slug": g.get("slug"), "description": g.get("description")} for g in (candidates.get("gaps") or [])],
            "user_info_gaps": [{"slug": ug.get("slug"), "description": ug.get("description")} for ug in (candidates.get("user_info_gaps") or [])],
            "resolutions": [{"slug": r.get("slug"), "summary": r.get("summary")} for r in (candidates.get("resolutions") or [])],
            "feedback": [{"slug": fb.get("slug"), "summary": fb.get("summary")} for fb in (candidates.get("feedback") or [])],
        },
    }
    return system_prompt, json.dumps(user_payload, ensure_ascii=False)


def _fallback_extract(
    *,
    query_text: str,
    diagnostics: dict[str, Any],
) -> dict[str, Any]:
    escalated = bool(diagnostics.get("escalation")) or diagnostics.get("status") == "escalated"
    intent = str(diagnostics.get("intent") or "support_request").strip() or "support_request"
    issue_slug = slugify(intent, fallback="support-issue")
    title = intent.replace("_", " ").title()
    summary = scrub_pii(query_text)[:240] or f"Customer submitted a {title} request."

    user_gaps_out = []
    for idx, g in enumerate(diagnostics.get("gaps") or []):
        g_text = scrub_pii(g).strip()
        if not g_text:
            continue
        user_gaps_out.append(
            {
                "slug": slugify(g_text[:48], fallback=f"user-gap-{idx+1}"),
                "description": g_text,
                "gap_category": "missing_troubleshooting_detail",
                "reply_pattern": "partial_reply",
                "reply_quality": "partial",
                "confidence": 0.75,
            }
        )

    kb_gaps_out = []
    evidence = diagnostics.get("evidence") or []
    if escalated and not evidence:
        kb_gaps_out.append(
            {
                "slug": f"kb-{issue_slug}",
                "description": f"No Knowledge Base guidance matched escalated request for {title}.",
                "gap_type": "escalated_without_kb",
                "confidence": 0.7,
            }
        )

    return {
        "summary": summary,
        "issues": [
            {
                "slug": issue_slug,
                "title": title,
                "category": "how_to" if intent in {"question", "how_to"} else "other",
                "issue_type": "doc_gap" if kb_gaps_out else "other",
                "owner_team": "support",
                "description": scrub_pii(diagnostics.get("reasoning") or summary),
                "status": "open" if escalated else "resolved",
                "confidence": 0.7,
                "evidence": summary[:160],
            }
        ],
        "features": [],
        "kb_gaps": kb_gaps_out,
        "user_info_gaps": user_gaps_out,
        "resolution": {
            "slug": f"{'escalated' if escalated else 'resolved'}-{issue_slug}",
            "summary": "Escalated to human support specialist" if escalated else "Resolved by AI support assistant",
            "actor_type": "human_escalation" if escalated else "ai_assistant",
            "outcome": "escalated" if escalated else "resolved",
            "resolution_confirmed": not escalated,
        },
        "feedback": [],
        "issue_affects_feature": [],
    }


def _normalize_feature_slug(raw_slug: str | None, name: str | None) -> str | None:
    slug = slugify(raw_slug or name, fallback="")
    if slug in _GENERIC_FEATURE_SLUGS:
        return None
    name_clean = str(name or "").strip().lower()
    if name_clean in {"general inquiry", "general", "none", "n/a", "unknown"}:
        return None
    return slug


def _assemble_subgraph_json(
    *,
    company_id: str,
    company_name: str,
    company_domain: str,
    request_id: str,
    conversation_id: str,
    customer_id: str,
    created_at: Any,
    query_text: str,
    messages: list[dict[str, Any]],
    diagnostics: dict[str, Any],
    extracted: dict[str, Any],
) -> dict[str, Any]:
    created_iso, created_day, created_week = _iso_parts(created_at)
    escalated = bool(diagnostics.get("escalation")) or str(diagnostics.get("status") or "") == "escalated"
    clean_query = scrub_pii(query_text)[:1000]
    clean_summary = scrub_pii(extracted.get("summary") or clean_query or "Customer support request")[:600]
    severity = _severity_label(diagnostics.get("severity"), escalation=escalated)
    evidence_records = diagnostics.get("evidence") or []
    kb_hit_count = len(evidence_records)
    top_chunk_rel = max(
        [float(ev.get("relevance") or 0.0) for ev in evidence_records if isinstance(ev, dict)],
        default=0.0,
    )
    has_screenshot = bool(diagnostics.get("has_screenshot")) or any(
        bool(m.get("storage_path")) for m in messages if isinstance(m, dict)
    )
    turn_count = max(1, len([m for m in messages if isinstance(m, dict) and m.get("role") == "user"]))
    sat = str(diagnostics.get("customer_satisfaction") or "unclear").strip().lower() or "unclear"
    effort = str(diagnostics.get("customer_effort") or "moderate").strip().lower() or "moderate"
    res_status = str(diagnostics.get("resolution_status") or ("escalated" if escalated else "resolved")).strip()

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen_nodes: set[str] = set()

    def add_node(nid: str, label: str, key: str, props: dict[str, Any], embed_text: str | None = None) -> None:
        if nid in seen_nodes:
            return
        seen_nodes.add(nid)
        entry: dict[str, Any] = {"id": nid, "label": label, "key": key, "properties": props}
        if embed_text:
            entry["embed_text"] = embed_text
        nodes.append(entry)

    comp_nid = f"Company:{company_id}"
    cust_nid = f"Customer:{customer_id}"
    req_nid = f"Request:{request_id}"

    add_node(
        comp_nid,
        "Company",
        "id",
        {"id": company_id, "name": company_name or company_id, "domain": company_domain or ""},
    )
    add_node(
        cust_nid,
        "Customer",
        "id",
        {"id": customer_id, "company_id": company_id, "last_seen_at": created_iso},
    )
    add_node(
        req_nid,
        "Request",
        "request_id",
        {
            "request_id": request_id,
            "conversation_id": conversation_id,
            "company_id": company_id,
            "intent": str(diagnostics.get("intent") or "support_request"),
            "status": str(diagnostics.get("status") or ("escalated" if escalated else "completed")),
            "severity": severity,
            "action": str(diagnostics.get("action") or ("escalate" if escalated else "respond")),
            "resolution_status": res_status,
            "customer_satisfaction": sat,
            "escalation": escalated,
            "customer_effort": effort,
            "has_screenshot": has_screenshot,
            "turn_count": turn_count,
            "kb_hit_count": kb_hit_count,
            "top_chunk_relevance": round(top_chunk_rel, 4),
            "query_text": clean_query,
            "summary": clean_summary,
            "created_at": created_iso,
            "created_day": created_day,
            "created_week": created_week,
        },
        embed_text=f"{clean_summary}\nCustomer query: {clean_query}",
    )

    edges.append({"type": "HAS_CUSTOMER", "from": comp_nid, "to": cust_nid, "properties": {"company_id": company_id}})
    edges.append(
        {
            "type": "SUBMITTED",
            "from": cust_nid,
            "to": req_nid,
            "properties": {"created_at": created_iso, "company_id": company_id},
        }
    )

    issue_nids: dict[str, str] = {}
    for raw_issue in extracted.get("issues") or []:
        if not isinstance(raw_issue, dict):
            continue
        title = scrub_pii(raw_issue.get("title") or "").strip()
        slug = slugify(raw_issue.get("slug") or title, fallback="")
        if not slug:
            continue
        desc = scrub_pii(raw_issue.get("description") or title).strip()
        iss_nid = f"Issue:{slug}"
        issue_nids[slug] = iss_nid
        add_node(
            iss_nid,
            "Issue",
            "slug",
            {
                "slug": slug,
                "company_id": company_id,
                "title": title or slug.replace("-", " ").title(),
                "category": str(raw_issue.get("category") or "other"),
                "issue_type": str(raw_issue.get("issue_type") or "other"),
                "owner_team": str(raw_issue.get("owner_team") or "support"),
                "description": desc,
                "status": str(raw_issue.get("status") or ("open" if escalated else "resolved")),
                "first_seen_at": created_iso,
                "last_seen_at": created_iso,
            },
            embed_text=f"{title}: {desc}",
        )
        edges.append(
            {
                "type": "REPORTS",
                "from": req_nid,
                "to": iss_nid,
                "properties": {
                    "confidence": float(raw_issue.get("confidence") or 0.8),
                    "status": str(raw_issue.get("status") or ("open" if escalated else "resolved")),
                    "evidence": scrub_pii(raw_issue.get("evidence") or "")[:300],
                    "timestamp": created_iso,
                },
            }
        )

    feature_nids: dict[str, str] = {}
    for raw_feat in extracted.get("features") or []:
        if not isinstance(raw_feat, dict):
            continue
        fname = scrub_pii(raw_feat.get("name") or "").strip()
        fslug = _normalize_feature_slug(raw_feat.get("slug"), fname)
        if not fslug:
            continue
        fdesc = scrub_pii(raw_feat.get("description") or fname).strip()
        feat_nid = f"Feature:{fslug}"
        feature_nids[fslug] = feat_nid
        add_node(
            feat_nid,
            "Feature",
            "slug",
            {
                "slug": fslug,
                "company_id": company_id,
                "name": fname or fslug.replace("-", " ").title(),
                "area": str(raw_feat.get("area") or "core"),
                "flow_stage": str(raw_feat.get("flow_stage") or "usage"),
                "owner_team": str(raw_feat.get("owner_team") or "product"),
                "description": fdesc,
            },
            embed_text=f"{fname}: {fdesc}",
        )
        edges.append(
            {
                "type": "TOUCHES_FEATURE",
                "from": req_nid,
                "to": feat_nid,
                "properties": {
                    "confidence": float(raw_feat.get("confidence") or 0.8),
                    "evidence": scrub_pii(raw_feat.get("evidence") or "")[:300],
                },
            }
        )

    for rel in extracted.get("issue_affects_feature") or []:
        if not isinstance(rel, dict):
            continue
        islug = slugify(rel.get("issue_slug"), fallback="")
        fslug = _normalize_feature_slug(rel.get("feature_slug"), rel.get("feature_slug"))
        if islug in issue_nids and fslug in feature_nids:
            edges.append(
                {
                    "type": "AFFECTS",
                    "from": issue_nids[islug],
                    "to": feature_nids[fslug],
                    "properties": {
                        "confidence": float(rel.get("confidence") or 0.8),
                        "status": str(rel.get("status") or ("open" if escalated else "resolved")),
                    },
                }
            )

    raw_kb_gaps = extracted.get("kb_gaps")
    if raw_kb_gaps is None:
        raw_kb_gaps = [
            g
            for g in (extracted.get("gaps") or [])
            if isinstance(g, dict)
            and str(g.get("gap_type") or "") in {"missing_doc", "ambiguous_doc", "outdated_doc", "escalated_without_kb"}
        ]
    for raw_gap in raw_kb_gaps or []:
        if not isinstance(raw_gap, dict):
            continue
        gdesc = scrub_pii(raw_gap.get("description") or "").strip()
        gslug = slugify(raw_gap.get("slug") or gdesc[:48], fallback="")
        gtype = str(raw_gap.get("gap_type") or "missing_doc").strip()
        if gtype not in {"missing_doc", "ambiguous_doc", "outdated_doc", "escalated_without_kb"}:
            continue
        if not gslug or not gdesc:
            continue
        gap_nid = f"KnowledgeGap:{gslug}"
        add_node(
            gap_nid,
            "KnowledgeGap",
            "slug",
            {
                "slug": gslug,
                "company_id": company_id,
                "description": gdesc,
                "gap_type": gtype,
            },
            embed_text=gdesc,
        )
        edges.append(
            {
                "type": "ENCOUNTERED_GAP",
                "from": req_nid,
                "to": gap_nid,
                "properties": {"confidence": float(raw_gap.get("confidence") or 0.8)},
            }
        )

    for raw_ugap in extracted.get("user_info_gaps") or []:
        if not isinstance(raw_ugap, dict):
            continue
        udesc = scrub_pii(raw_ugap.get("description") or "").strip()
        uslug = slugify(raw_ugap.get("slug") or udesc[:48], fallback="")
        if not uslug or not udesc:
            continue
        ugap_nid = f"UserInfoGap:{uslug}"
        gap_cat = str(raw_ugap.get("gap_category") or "missing_troubleshooting_detail")
        reply_pat = str(raw_ugap.get("reply_pattern") or "partial_reply")
        reply_qual = str(raw_ugap.get("reply_quality") or "partial")
        add_node(
            ugap_nid,
            "UserInfoGap",
            "slug",
            {
                "slug": uslug,
                "company_id": company_id,
                "description": udesc,
                "gap_category": gap_cat,
                "reply_pattern": reply_pat,
            },
            embed_text=f"{gap_cat} ({reply_pat}): {udesc}",
        )
        edges.append(
            {
                "type": "LACKED_USER_INFO",
                "from": req_nid,
                "to": ugap_nid,
                "properties": {
                    "confidence": float(raw_ugap.get("confidence") or 0.8),
                    "reply_quality": reply_qual,
                },
            }
        )

    for ev in evidence_records:
        if not isinstance(ev, dict):
            continue
        chunk_id = str(ev.get("chunk_id") or ev.get("id") or "").strip()
        doc_id = str(ev.get("document_id") or "").strip()
        if not chunk_id:
            if not doc_id:
                continue
            chunk_id = f"{doc_id}:{ev.get('section') or 'chunk'}"
        kc_nid = f"KnowledgeChunk:{chunk_id}"
        add_node(
            kc_nid,
            "KnowledgeChunk",
            "chunk_id",
            {
                "chunk_id": chunk_id,
                "document_id": doc_id,
                "document_title": str(ev.get("document_title") or ""),
                "section": str(ev.get("section") or ""),
                "pages": str(ev.get("pages") or ""),
                "kb_version": str(ev.get("kb_version") or ""),
                "company_id": company_id,
            },
        )
        edges.append(
            {
                "type": "RETRIEVED",
                "from": req_nid,
                "to": kc_nid,
                "properties": {
                    "relevance": float(ev.get("relevance") or 0.0),
                    "applicability": str(ev.get("applicability") or "unknown"),
                    "validation_status": str(ev.get("validation_status") or "unknown"),
                },
            }
        )

    raw_res = extracted.get("resolution")
    if isinstance(raw_res, dict) and (raw_res.get("slug") or raw_res.get("summary")):
        rslug = slugify(raw_res.get("slug") or raw_res.get("summary"), fallback="resolution")
        rsummary = scrub_pii(raw_res.get("summary") or "Handled support request").strip()
        actor_type = str(
            raw_res.get("actor_type")
            or ("human_escalation" if escalated else "ai_assistant")
        )
        outcome = str(raw_res.get("outcome") or ("escalated" if escalated else "resolved"))
        res_nid = f"Resolution:{rslug}"
        add_node(
            res_nid,
            "Resolution",
            "slug",
            {
                "slug": rslug,
                "company_id": company_id,
                "summary": rsummary,
                "actor_type": actor_type,
            },
            embed_text=rsummary,
        )
        edges.append(
            {
                "type": "HANDLED_WITH",
                "from": req_nid,
                "to": res_nid,
                "properties": {
                    "actor_type": actor_type,
                    "outcome": outcome,
                    "satisfaction": sat,
                    "escalation": escalated,
                    "resolution_confirmed": bool(raw_res.get("resolution_confirmed", not escalated)),
                    "created_day": created_day,
                },
            }
        )

    for raw_fb in extracted.get("feedback") or []:
        if not isinstance(raw_fb, dict):
            continue
        fbsum = scrub_pii(raw_fb.get("summary") or "").strip()
        fbslug = slugify(raw_fb.get("slug") or fbsum[:48], fallback="")
        if not fbslug or not fbsum:
            continue
        fb_nid = f"Feedback:{fbslug}"
        fb_kind = str(raw_fb.get("kind") or "confusion")
        add_node(
            fb_nid,
            "Feedback",
            "slug",
            {
                "slug": fbslug,
                "company_id": company_id,
                "kind": fb_kind,
                "summary": fbsum,
            },
            embed_text=f"{fb_kind}: {fbsum}",
        )
        edges.append(
            {
                "type": "EXPRESSED",
                "from": req_nid,
                "to": fb_nid,
                "properties": {
                    "kind": fb_kind,
                    "confidence": float(raw_fb.get("confidence") or 0.75),
                    "evidence": scrub_pii(raw_fb.get("evidence") or "")[:300],
                },
            }
        )

    return {
        "company_id": company_id,
        "request_id": request_id,
        "conversation_id": conversation_id,
        "nodes": nodes,
        "edges": edges,
    }


def upsert_subgraph_job(
    pool,
    *,
    request_id: str,
    conversation_id: str,
    company_id: str,
    status: str,
    subgraph_json: dict[str, Any] | None = None,
    rag_links: list[dict[str, Any]] | dict[str, Any] | None = None,
    last_error: str | None = None,
    increment_attempts: bool = False,
) -> None:
    if not pool or not hasattr(pool, "connection"):
        return
    clean_sub = _strip_embeddings_for_pg(subgraph_json) if subgraph_json is not None else None
    rag_param = Jsonb(rag_links) if rag_links is not None else None
    inc = 1 if increment_attempts else 0
    with pool.connection() as conn:
        conn.execute(
            """
            INSERT INTO public.support_intelligence_subgraphs (
                request_id,
                conversation_id,
                company_id,
                status,
                attempts,
                last_error,
                subgraph_json,
                rag_links,
                created_at,
                updated_at
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, COALESCE(%s::jsonb, '{}'::jsonb), NOW(), NOW()
            )
            ON CONFLICT (request_id) DO UPDATE SET
                conversation_id = EXCLUDED.conversation_id,
                company_id = EXCLUDED.company_id,
                status = EXCLUDED.status,
                attempts = public.support_intelligence_subgraphs.attempts + %s,
                last_error = EXCLUDED.last_error,
                subgraph_json = COALESCE(EXCLUDED.subgraph_json, public.support_intelligence_subgraphs.subgraph_json),
                rag_links = COALESCE(%s::jsonb, public.support_intelligence_subgraphs.rag_links),
                updated_at = NOW();
            """,
            (
                str(request_id),
                str(conversation_id),
                str(company_id),
                status,
                inc,
                last_error,
                Jsonb(clean_sub) if clean_sub is not None else None,
                rag_param,
                inc,
                rag_param,
            ),
        )


def get_subgraph_job_counts(pool, company_id: str) -> dict[str, Any]:
    counts = {
        "pending": 0,
        "processing": 0,
        "completed": 0,
        "failed": 0,
        "total_terminal_requests": 0,
        "last_projected_at": None,
    }
    if not pool or not hasattr(pool, "connection"):
        return counts
    try:
        with pool.connection() as conn:
            res_sub = conn.execute(
                """
                SELECT status, count(*) AS cnt, max(updated_at) AS max_updated
                FROM public.support_intelligence_subgraphs
                WHERE company_id = %s
                GROUP BY status;
                """,
                (company_id,),
            ).fetchall()
            latest = None
            for r in res_sub or []:
                st = str(r.get("status") or "")
                if st in counts:
                    counts[st] = int(r.get("cnt") or 0)
                mu = r.get("max_updated")
                if mu and (latest is None or mu > latest):
                    latest = mu
            if latest is not None:
                counts["last_projected_at"] = (
                    latest.isoformat() if hasattr(latest, "isoformat") else str(latest)
                )

            res_req = conn.execute(
                """
                SELECT count(*) AS total_req
                FROM public.conversation_requests cr
                JOIN public.conversation_ownership co
                  ON co.conversation_id = cr.conversation_id
                WHERE co.company_id = %s
                  AND cr.status IN ('completed', 'escalated');
                """,
                (company_id,),
            ).fetchone()
            if res_req:
                counts["total_terminal_requests"] = int(res_req.get("total_req") or 0)
    except Exception as exc:
        logger.debug("Unable to fetch subgraph job counts for %s: %s", company_id, exc)
    return counts


def list_completed_subgraphs(pool, company_id: str) -> list[dict[str, Any]]:
    if not pool or not hasattr(pool, "connection"):
        return []
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT subgraph_json
            FROM public.support_intelligence_subgraphs
            WHERE company_id = %s
              AND status = 'completed'
              AND subgraph_json IS NOT NULL
            ORDER BY created_at ASC;
            """,
            (company_id,),
        ).fetchall()
    return [r["subgraph_json"] for r in (rows or []) if isinstance(r.get("subgraph_json"), dict)]


def list_unprojected_requests(pool, company_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    if not pool or not hasattr(pool, "connection"):
        return []
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT cr.request_id::text AS request_id,
                   cr.conversation_id::text AS conversation_id,
                   cr.status,
                   co.user_id::text AS user_id,
                   co.company_id,
                   cr.created_at
            FROM public.conversation_requests cr
            JOIN public.conversation_ownership co
              ON co.conversation_id = cr.conversation_id
            LEFT JOIN public.support_intelligence_subgraphs si
              ON si.request_id = cr.request_id::text
            WHERE co.company_id = %s
              AND cr.status IN ('completed', 'escalated')
              AND (
                    si.request_id IS NULL
                    OR si.status IN ('pending', 'failed')
                    OR (si.status = 'processing' AND si.updated_at < NOW() - INTERVAL '2 minutes')
              )
            ORDER BY cr.created_at ASC
            LIMIT %s;
            """,
            (company_id, int(limit)),
        ).fetchall()
    return list(rows or [])


def _hydrate_from_checkpoint_if_needed(pool, request_id: str, diagnostics: dict[str, Any]) -> dict[str, Any]:
    if diagnostics.get("reasoning") or diagnostics.get("gaps") or diagnostics.get("evidence"):
        return diagnostics
    try:
        from langgraph.checkpoint.postgres import PostgresSaver

        checkpointer = PostgresSaver(pool)
        tuple_res = checkpointer.get_tuple({"configurable": {"thread_id": str(request_id)}})
        vals = (tuple_res.checkpoint.get("channel_values") or {}) if tuple_res and tuple_res.checkpoint else {}
        if vals:
            merged = dict(diagnostics)
            for key in (
                "intent",
                "severity",
                "action",
                "resolution_status",
                "customer_satisfaction",
                "escalation",
                "customer_effort",
                "reasoning",
                "gaps",
                "collected_information",
                "unavailable_information",
            ):
                if merged.get(key) is None and vals.get(key) is not None:
                    merged[key] = vals[key]
            if not merged.get("evidence"):
                merged["evidence"] = _extract_evidence_records(vals)
            return merged
    except Exception as exc:
        logger.debug("Checkpoint hydration skipped for %s: %s", request_id, exc)
    return diagnostics


def hydrate_request_from_postgres(
    pool,
    *,
    request_id: str,
    company_id: str | None = None,
) -> dict[str, Any] | None:
    if not pool or not hasattr(pool, "connection"):
        return None
    with pool.connection() as conn:
        req = conn.execute(
            """
            SELECT cr.request_id::text AS request_id,
                   cr.conversation_id::text AS conversation_id,
                   cr.status,
                   cr.intent,
                   cr.original_query,
                   cr.created_at,
                   co.user_id::text AS user_id,
                   co.company_id
            FROM public.conversation_requests cr
            JOIN public.conversation_ownership co
              ON co.conversation_id = cr.conversation_id
            WHERE cr.request_id::text = %s;
            """,
            (str(request_id),),
        ).fetchone()
        if not req:
            return None
        resolved_company = company_id or str(req.get("company_id") or "crackers")
        conv_id = str(req["conversation_id"])

        comp = conn.execute(
            "SELECT id, name, domain FROM public.companies WHERE id = %s;",
            (resolved_company,),
        ).fetchone() or {"id": resolved_company, "name": resolved_company, "domain": ""}

        msgs = conn.execute(
            """
            SELECT role, content, storage_path, created_at
            FROM public.conversation_messages
            WHERE conversation_id::text = %s AND request_id::text = %s
            ORDER BY sequence_number ASC;
            """,
            (conv_id, str(request_id)),
        ).fetchall()
        if not msgs:
            msgs = conn.execute(
                """
                SELECT role, content, storage_path, created_at
                FROM public.conversation_messages
                WHERE conversation_id::text = %s
                ORDER BY sequence_number ASC;
                """,
                (conv_id,),
            ).fetchall()

        diag = conn.execute(
            """
            SELECT intent, severity, action, resolution_status, customer_satisfaction,
                   escalation, customer_effort, reasoning, collected_information,
                   unavailable_information, gaps, evidence
            FROM public.request_diagnostics
            WHERE request_id::text = %s;
            """,
            (str(request_id),),
        ).fetchone() or {}

    diagnostics = dict(diag)
    diagnostics.setdefault("intent", req.get("intent"))
    diagnostics.setdefault("status", req.get("status"))
    if diagnostics.get("escalation") is None:
        diagnostics["escalation"] = str(req.get("status") or "") == "escalated"
    diagnostics = _hydrate_from_checkpoint_if_needed(pool, str(request_id), diagnostics)

    user_msgs = [str(m.get("content") or "") for m in (msgs or []) if m.get("role") == "user" and m.get("content")]
    query_text = " | ".join(user_msgs[:3])
    if not query_text and isinstance(req.get("original_query"), dict):
        oq = req["original_query"]
        query_text = str(oq.get("text") or oq.get("combined_text") or "").strip()

    return {
        "request_id": str(req["request_id"]),
        "conversation_id": conv_id,
        "company_id": resolved_company,
        "company_name": str(comp.get("name") or resolved_company),
        "company_domain": str(comp.get("domain") or ""),
        "user_id": str(req.get("user_id") or "anonymous"),
        "created_at": req.get("created_at"),
        "status": str(req.get("status") or "completed"),
        "messages": list(msgs or []),
        "query_text": query_text,
        "diagnostics": diagnostics,
    }


def _extract_payload_from_state(
    pool,
    *,
    request_id: str,
    conversation_id: str,
    company_id: str,
    user_id: str | None,
    state: dict[str, Any],
) -> dict[str, Any]:
    msgs_out: list[dict[str, Any]] = []
    for m in state.get("messages") or []:
        if isinstance(m, dict):
            role = m.get("role") or ("user" if m.get("type") == "human" else "assistant")
            content = m.get("content") or ""
            storage_path = m.get("storage_path")
        else:
            mtype = getattr(m, "type", "")
            role = "user" if mtype == "human" else "assistant"
            content = getattr(m, "content", "") or ""
            extra = getattr(m, "additional_kwargs", {}) or {}
            storage_path = extra.get("storage_path")
        msgs_out.append({"role": role, "content": content, "storage_path": storage_path})

    query_text = ""
    ci = state.get("customer_input")
    if isinstance(ci, dict):
        query_text = str(ci.get("text") or ci.get("combined_text") or "").strip()
    if not query_text:
        user_msgs = [m["content"] for m in msgs_out if m["role"] == "user" and m["content"]]
        query_text = " | ".join(user_msgs[:3])

    status = str(state.get("status") or ("escalated" if state.get("escalation") else "completed"))
    diagnostics = {
        "intent": state.get("intent"),
        "status": status,
        "severity": state.get("severity"),
        "action": state.get("action"),
        "resolution_status": state.get("resolution_status"),
        "customer_satisfaction": state.get("customer_satisfaction"),
        "escalation": bool(state.get("escalation")) or status == "escalated",
        "customer_effort": state.get("customer_effort"),
        "reasoning": state.get("reasoning"),
        "collected_information": state.get("collected_information") or [],
        "unavailable_information": state.get("unavailable_information") or [],
        "gaps": state.get("gaps") or [],
        "evidence": _extract_evidence_records(state),
        "has_screenshot": bool(state.get("storage_path") or state.get("image_analysis")),
    }

    company_name = company_id
    company_domain = ""
    if pool and hasattr(pool, "connection"):
        try:
            with pool.connection() as conn:
                comp = conn.execute(
                    "SELECT name, domain FROM public.companies WHERE id = %s;",
                    (company_id,),
                ).fetchone()
                if comp:
                    company_name = str(comp.get("name") or company_id)
                    company_domain = str(comp.get("domain") or "")
        except Exception:
            pass

    return {
        "request_id": str(request_id),
        "conversation_id": str(conversation_id),
        "company_id": str(company_id),
        "company_name": company_name,
        "company_domain": company_domain,
        "user_id": str(user_id or state.get("user_id") or "anonymous"),
        "created_at": datetime.datetime.now(datetime.timezone.utc),
        "status": status,
        "messages": msgs_out,
        "query_text": query_text,
        "diagnostics": diagnostics,
    }


def extract_subgraph_with_llm(
    *,
    payload: dict[str, Any],
    candidates: dict[str, Any],
    llm_client: Any = None,
) -> dict[str, Any]:
    conv_lines = []
    for m in payload.get("messages") or []:
        role = str(m.get("role") or "user").upper()
        content = scrub_pii(m.get("content") or "").strip()
        if content:
            conv_lines.append(f"{role}: {content[:500]}")

    system_prompt, user_prompt = _build_extraction_prompt(
        company_id=payload["company_id"],
        company_name=payload.get("company_name") or payload["company_id"],
        conversation_lines=conv_lines,
        diagnostics=payload.get("diagnostics") or {},
        candidates=candidates,
    )

    extracted: dict[str, Any] = {}
    client = llm_client or _get_default_llm_client()
    try:
        resp = client.chat.completions.create(
            model=_get_llm_model(),
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
        )
        raw_content = resp.choices[0].message.content or ""
        extracted = _parse_json_response(raw_content)
    except Exception as exc:
        logger.warning("LLM subgraph extraction failed for %s; using deterministic fallback: %s", payload["request_id"], exc)

    if not extracted or not extracted.get("issues"):
        fallback = _fallback_extract(
            query_text=payload.get("query_text") or "",
            diagnostics=payload.get("diagnostics") or {},
        )
        if not extracted:
            extracted = fallback
        elif not extracted.get("issues"):
            extracted["issues"] = fallback["issues"]

    return _assemble_subgraph_json(
        company_id=payload["company_id"],
        company_name=payload.get("company_name") or payload["company_id"],
        company_domain=payload.get("company_domain") or "",
        request_id=payload["request_id"],
        conversation_id=payload["conversation_id"],
        customer_id=anonymize_customer_id(payload.get("user_id")),
        created_at=payload.get("created_at"),
        query_text=payload.get("query_text") or "",
        messages=payload.get("messages") or [],
        diagnostics=payload.get("diagnostics") or {},
        extracted=extracted,
    )


def ensure_company_graph_ready(
    pool,
    graph_pool: TenantRelateActorPool,
    company_id: str,
) -> dict[str, Any] | None:
    """Rebuild tenant `.rl` from Postgres `support_intelligence_subgraphs` if missing on disk."""
    if graph_pool.graph_file_exists(company_id):
        return None
    subgraphs = list_completed_subgraphs(pool, company_id)
    if not subgraphs:
        return {"rebuilt": False, "subgraphs": 0}
    stats = graph_pool.rebuild_company_graph(company_id, subgraphs)
    return {"rebuilt": True, "subgraphs": len(subgraphs), **stats}


def project_request_to_graph(
    pool,
    graph_pool: TenantRelateActorPool,
    *,
    request_id: str,
    company_id: str,
    conversation_id: str | None = None,
    user_id: str | None = None,
    state: dict[str, Any] | None = None,
    llm_client: Any = None,
) -> dict[str, Any]:
    if not is_intelligence_enabled():
        return {"status": "disabled", "request_id": request_id}

    payload = (
        _extract_payload_from_state(
            pool,
            request_id=request_id,
            conversation_id=conversation_id or str(state.get("conversation_id") or ""),
            company_id=company_id,
            user_id=user_id,
            state=state,
        )
        if state is not None
        else hydrate_request_from_postgres(pool, request_id=request_id, company_id=company_id)
    )

    if not payload:
        return {"status": "not_found", "request_id": request_id}

    if payload["status"] not in TERMINAL_STATUSES:
        return {"status": "skipped_non_terminal", "request_id": request_id}

    conv_id = payload["conversation_id"]
    upsert_subgraph_job(
        pool,
        request_id=request_id,
        conversation_id=conv_id,
        company_id=company_id,
        status="processing",
        increment_attempts=True,
    )

    try:
        ensure_company_graph_ready(pool, graph_pool, company_id)
        diag = payload.get("diagnostics") or {}
        gap_query = " ".join(str(g) for g in (diag.get("gaps") or []))[:400]
        issue_query = f"{payload.get('query_text', '')} {diag.get('reasoning', '')}".strip()[:500]
        candidates = graph_pool.hybrid_candidates(company_id, issue_query=issue_query, gap_query=gap_query, limit=6)

        subgraph = extract_subgraph_with_llm(
            payload=payload,
            candidates=candidates,
            llm_client=llm_client,
        )
        ingest_result = graph_pool.ingest_subgraph_and_crosslink(company_id, subgraph)

        upsert_subgraph_job(
            pool,
            request_id=request_id,
            conversation_id=conv_id,
            company_id=company_id,
            status="completed",
            subgraph_json=subgraph,
            rag_links={
                "issues": ingest_result.get("rag_issue_links") or [],
                "requests": ingest_result.get("rag_request_links") or [],
            },
            last_error=None,
        )
        return {"status": "completed", "request_id": request_id, "ingest": ingest_result}
    except Exception as exc:
        logger.exception("Failed to project request %s to support intelligence graph", request_id)
        upsert_subgraph_job(
            pool,
            request_id=request_id,
            conversation_id=conv_id,
            company_id=company_id,
            status="failed",
            last_error=str(exc)[:1000],
        )
        return {"status": "failed", "request_id": request_id, "error": str(exc)}


def mark_company_subgraphs_pending(pool, company_id: str) -> None:
    """Reset completed subgraph statuses to pending so a batched re-extraction can run."""
    if not pool or not hasattr(pool, "connection"):
        return
    with pool.connection() as conn:
        conn.execute(
            """
            UPDATE public.support_intelligence_subgraphs
            SET status = 'pending', updated_at = NOW()
            WHERE company_id = %s;
            """,
            (company_id,),
        )


def backfill_company_requests(
    pool,
    graph_pool: TenantRelateActorPool,
    company_id: str,
    *,
    limit: int = 50,
    llm_client: Any = None,
) -> dict[str, Any]:
    ensure_company_graph_ready(pool, graph_pool, company_id)
    pending = list_unprojected_requests(pool, company_id, limit=limit)
    processed = 0
    succeeded = 0
    failed = 0
    for row in pending:
        req_id = str(row["request_id"])
        processed += 1
        res = project_request_to_graph(
            pool,
            graph_pool,
            request_id=req_id,
            company_id=company_id,
            conversation_id=str(row["conversation_id"]),
            user_id=str(row.get("user_id") or "anonymous"),
            state=None,
            llm_client=llm_client,
        )
        if res.get("status") == "completed":
            succeeded += 1
        elif res.get("status") == "failed":
            failed += 1
    return {
        "company_id": company_id,
        "processed": processed,
        "succeeded": succeeded,
        "failed": failed,
    }


def schedule_intelligence_projection(
    pool,
    graph_pool: TenantRelateActorPool | None,
    *,
    request_id: str,
    conversation_id: str,
    company_id: str,
    user_id: str | None = None,
    state: dict[str, Any] | None = None,
    status: str | None = None,
) -> Future | None:
    if not is_intelligence_enabled() or graph_pool is None:
        return None
    if not pool or not hasattr(pool, "connection"):
        return None
    effective_status = status or (state or {}).get("status")
    if effective_status not in TERMINAL_STATUSES:
        return None

    req_key = str(request_id)
    with _INFLIGHT_LOCK:
        if req_key in _INFLIGHT_REQUESTS:
            return None
        _INFLIGHT_REQUESTS.add(req_key)

    state_snapshot = dict(state) if state is not None else None

    def _job() -> dict[str, Any]:
        try:
            return project_request_to_graph(
                pool,
                graph_pool,
                request_id=req_key,
                company_id=str(company_id or "crackers"),
                conversation_id=str(conversation_id),
                user_id=user_id,
                state=state_snapshot,
            )
        finally:
            with _INFLIGHT_LOCK:
                _INFLIGHT_REQUESTS.discard(req_key)

    return _EXECUTOR.submit(_job)


def schedule_startup_backfill(
    pool,
    graph_pool: TenantRelateActorPool | None,
    *,
    limit_per_company: int = 100,
) -> Future | None:
    """
    Asynchronously backfill any unprojected terminal requests across all companies
    at server startup so historical data is present in each tenant's graph immediately.
    """
    if not is_intelligence_enabled() or graph_pool is None:
        return None
    if os.getenv("SUPPORT_INTELLIGENCE_AUTO_BACKFILL", "true").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }:
        return None
    if not pool or not hasattr(pool, "connection"):
        return None

    def _run_startup_backfill() -> dict[str, Any]:
        summary: dict[str, Any] = {}
        try:
            with pool.connection() as conn:
                rows = conn.execute("SELECT id FROM public.companies;").fetchall()
            company_ids = [str(r["id"]) for r in (rows or []) if r.get("id")]
        except Exception as exc:
            logger.debug("Startup backfill could not list companies: %s", exc)
            return summary

        for cid in company_ids:
            try:
                ensure_company_graph_ready(pool, graph_pool, cid)
                pending = list_unprojected_requests(pool, cid, limit=1)
                if not pending:
                    continue
                summary[cid] = backfill_company_requests(
                    pool,
                    graph_pool,
                    cid,
                    limit=limit_per_company,
                )
            except Exception as exc:
                logger.warning("Startup backfill failed for company %s: %s", cid, exc)
                summary[cid] = {"error": str(exc)}
        return summary

    return _EXECUTOR.submit(_run_startup_backfill)
