"""
Finalized Support Intelligence Graph Schema v1.1 & Deterministic Cypher Primitives.

Used by the Admin Intelligence Retrieval Pipeline:
  1. GraphRAG entry (`graphrag_search_and_expand`): Vector+Fulltext RRF -> neighborhood traversal
  2. Deterministic Cypher Primitives (`PRIMITIVES`): LLM selects primitive name + typed params
  3. Custom Read-Only Cypher Fallback: only used when no primitive matches
"""
from __future__ import annotations

from typing import Any

SCHEMA_DOC = """Finalized RelateDB Schema v1.1 (Physically Isolated `.rl` per company):
Nodes:
- Company {id, name, domain}
- Customer {id, company_id, last_seen_at}  (NOTE: customer id is ONLY on Customer.id, NOT on Request)
- Request {request_id, conversation_id, company_id, intent, status, severity, action,
           resolution_status, customer_satisfaction, escalation, customer_effort,
           has_screenshot, turn_count, kb_hit_count, top_chunk_relevance,
           query_text, summary, created_at, created_day, created_week}
  (NOTE: customer_satisfaction is string 'satisfied'|'neutral'|'dissatisfied'|'unclear' and
   customer_effort is string 'low'|'moderate'|'high' — NEVER apply numeric >= or avg() to them)
- Issue {slug, company_id, title, category, issue_type, owner_team, description, status, first_seen_at, last_seen_at}
- Feature {slug, company_id, name, area, flow_stage, owner_team, description}
- KnowledgeGap {slug, company_id, description, gap_type}
  (STRICTLY Knowledge Base documentation/policy blind spots: gap_type IN ['missing_doc','ambiguous_doc','outdated_doc','escalated_without_kb'])
- UserInfoGap {slug, company_id, description, gap_category, reply_pattern}
  (Gaps in what the CUSTOMER answered/supplied to assistant follow-up questions:
   gap_category IN ['unanswered_followup','missing_troubleshooting_detail','missing_screenshot_or_logs','vague_response','skipped_question'],
   reply_pattern IN ['unresponsive','partial_reply','refused_or_unable','unclear_reply','off_topic'])
- KnowledgeChunk {chunk_id, document_id, document_title, section, pages, kb_version, company_id}
- Resolution {slug, company_id, summary, actor_type}  (actor_type: 'ai_assistant' | 'human_escalation')
- Feedback {slug, company_id, kind, summary}

Relationships:
- (Company)-[:HAS_CUSTOMER]->(Customer)
- (Customer)-[:SUBMITTED {created_at}]->(Request)
- (Request)-[:REPORTS {confidence, status, evidence, timestamp}]->(Issue)
- (Request)-[:TOUCHES_FEATURE {confidence, evidence}]->(Feature)
- (Issue)-[:AFFECTS {confidence, status}]->(Feature)
- (Request)-[:ENCOUNTERED_GAP {confidence}]->(KnowledgeGap)
- (Request)-[:LACKED_USER_INFO {confidence, reply_quality}]->(UserInfoGap)
- (Request)-[:RETRIEVED {relevance, applicability, validation_status}]->(KnowledgeChunk)
- (Request)-[:HANDLED_WITH {actor_type, outcome, satisfaction, escalation, resolution_confirmed, created_day}]->(Resolution)
- (Request)-[:EXPRESSED {kind, confidence, evidence}]->(Feedback)
- Cross-conversation RAG edges:
  - (Issue)-[:RELATED_TO {similarity, relation_type, status}]->(Issue)
  - (Request)-[:SIMILAR_REQUEST {similarity, scope}]->(Request)
  - (Request)-[:FOLLOWS_CUSTOMER_HISTORY {similarity, customer_id}]->(Request)"""


PRIMITIVES: dict[str, dict[str, Any]] = {
    "top_issues_breakdown": {
        "description": "Rank normalized Issues by request volume, affected customers, escalations, AI resolutions, and owner team. Optional filters: escalated_only (bool), owner_team (str), since_day (YYYY-MM-DD), limit (int).",
        "defaults": {"escalated_only": False, "owner_team": "", "since_day": "", "limit": 15},
        "cypher": """
            MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[:REPORTS]->(i:Issue)
            WHERE ($escalated_only = false OR r.escalation = true)
              AND ($owner_team = '' OR i.owner_team = $owner_team)
              AND ($since_day = '' OR r.created_day >= $since_day)
            OPTIONAL MATCH (r)-[h:HANDLED_WITH]->(res:Resolution)
            RETURN i.slug AS issue_slug,
                   i.title AS title,
                   i.category AS category,
                   i.issue_type AS issue_type,
                   i.owner_team AS owner_team,
                   count(DISTINCT r.request_id) AS total_requests,
                   count(DISTINCT cu.id) AS unique_customers,
                   count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                   count(DISTINCT CASE WHEN h.actor_type = 'ai_assistant' AND h.outcome = 'resolved' THEN r.request_id END) AS resolved_by_ai_count
            ORDER BY total_requests DESC, escalated_count DESC
            LIMIT $limit
        """,
    },
    "feature_friction_ranking": {
        "description": "Rank product Features by complaints/friction, unique customers, escalations, user feedback samples, and linked issues. Optional filters: flow_stage (str), limit (int).",
        "defaults": {"flow_stage": "", "limit": 15},
        "cypher": """
            MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[:TOUCHES_FEATURE]->(f:Feature)
            WHERE ($flow_stage = '' OR f.flow_stage = $flow_stage)
            OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
            OPTIONAL MATCH (r)-[:EXPRESSED]->(fb:Feedback)
            RETURN f.slug AS feature_slug,
                   f.name AS feature_name,
                   f.area AS area,
                   f.flow_stage AS flow_stage,
                   f.owner_team AS owner_team,
                   count(DISTINCT r.request_id) AS total_requests,
                   count(DISTINCT cu.id) AS unique_customers,
                   count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                   collect(DISTINCT i.slug)[0..5] AS issue_slugs,
                   collect(DISTINCT fb.summary)[0..5] AS feedback_samples
            ORDER BY total_requests DESC, escalated_count DESC
            LIMIT $limit
        """,
    },
    "kb_escalation_audit": {
        "description": "Analyze where Knowledge Base chunks failed to prevent escalations, pairing retrieved chunks/sections with encountered KnowledgeGaps and affected Issues. Optional filter: limit (int).",
        "defaults": {"limit": 20},
        "cypher": """
            MATCH (r:Request)
            WHERE r.escalation = true
            OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
            OPTIONAL MATCH (r)-[ret:RETRIEVED]->(kc:KnowledgeChunk)
            OPTIONAL MATCH (r)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
            RETURN kc.document_id AS document_id,
                   kc.document_title AS document_title,
                   kc.section AS section,
                   kc.pages AS pages,
                   kc.chunk_id AS chunk_id,
                   ret.relevance AS relevance,
                   ret.applicability AS applicability,
                   count(DISTINCT r.request_id) AS escalated_requests,
                   collect(DISTINCT i.slug)[0..5] AS issue_slugs,
                   collect(DISTINCT kg.slug)[0..5] AS gap_slugs,
                   collect(DISTINCT kg.description)[0..5] AS gap_descriptions
            ORDER BY escalated_requests DESC
            LIMIT $limit
        """,
    },
    "knowledge_gaps_summary": {
        "description": "Rank Knowledge Base blind spots (KnowledgeGap: missing/ambiguous/outdated docs) across requests by frequency, escalations, gap_type, and affected issues. Optional filter: limit (int).",
        "defaults": {"limit": 15},
        "cypher": """
            MATCH (r:Request)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
            OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
            OPTIONAL MATCH (r)-[:RETRIEVED]->(kc:KnowledgeChunk)
            RETURN kg.slug AS gap_slug,
                   kg.gap_type AS gap_type,
                   kg.description AS description,
                   count(DISTINCT r.request_id) AS total_requests,
                   count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                   collect(DISTINCT i.slug)[0..5] AS issue_slugs,
                   collect(DISTINCT kc.chunk_id)[0..5] AS kb_chunks
            ORDER BY escalated_count DESC, total_requests DESC
            LIMIT $limit
        """,
    },
    "user_info_gaps_summary": {
        "description": "Analyze customer reply behavior and information gaps when answering assistant follow-up questions (UserInfoGap: missing troubleshooting details, partial/vague replies, skipped questions). Optional filters: gap_category (str), limit (int).",
        "defaults": {"gap_category": "", "limit": 15},
        "cypher": """
            MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[lu:LACKED_USER_INFO]->(ug:UserInfoGap)
            WHERE ($gap_category = '' OR ug.gap_category = $gap_category)
            OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
            RETURN ug.slug AS gap_slug,
                   ug.gap_category AS gap_category,
                   ug.reply_pattern AS reply_pattern,
                   ug.description AS description,
                   count(DISTINCT r.request_id) AS total_requests,
                   count(DISTINCT cu.id) AS unique_customers,
                   count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                   collect(DISTINCT lu.reply_quality)[0..5] AS reply_qualities,
                   collect(DISTINCT i.slug)[0..5] AS issue_slugs
            ORDER BY total_requests DESC, escalated_count DESC
            LIMIT $limit
        """,
    },
    "issue_deep_dive": {
        "description": "Inspect full connected subgraph around one Issue slug: requests, customers, features, KB gaps, user info/reply gaps, KB chunks, resolutions, feedback, and RAG-related issues. Required param: issue_slug (str).",
        "defaults": {"issue_slug": ""},
        "cypher": """
            MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[rep:REPORTS]->(i:Issue {slug: $issue_slug})
            OPTIONAL MATCH (r)-[:TOUCHES_FEATURE]->(f:Feature)
            OPTIONAL MATCH (r)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
            OPTIONAL MATCH (r)-[:LACKED_USER_INFO]->(ug:UserInfoGap)
            OPTIONAL MATCH (r)-[ret:RETRIEVED]->(kc:KnowledgeChunk)
            OPTIONAL MATCH (r)-[h:HANDLED_WITH]->(res:Resolution)
            OPTIONAL MATCH (r)-[:EXPRESSED]->(fb:Feedback)
            RETURN r.request_id AS request_id,
                   r.conversation_id AS conversation_id,
                   cu.id AS customer_id,
                   r.created_day AS created_day,
                   r.status AS status,
                   r.severity AS severity,
                   r.escalation AS escalation,
                   r.customer_satisfaction AS satisfaction,
                   r.query_text AS query_text,
                   r.summary AS summary,
                   rep.confidence AS confidence,
                   rep.evidence AS evidence,
                   collect(DISTINCT f.slug) AS features,
                   collect(DISTINCT kg.slug) AS gaps,
                   collect(DISTINCT ug.slug) AS user_info_gaps,
                   collect(DISTINCT {chunk_id: kc.chunk_id, doc: kc.document_title, section: kc.section}) AS kb_chunks,
                   collect(DISTINCT {actor: h.actor_type, outcome: h.outcome, resolution: res.summary})[0..2] AS resolutions,
                   collect(DISTINCT fb.summary) AS feedback
            ORDER BY r.created_day ASC
        """,
    },
    "cross_conversation_links": {
        "description": "Retrieve RAG-discovered cross-conversation relationships: 'related_issues' (Issue RELATED_TO Issue), 'similar_requests' (cross-customer SIMILAR_REQUEST), or 'returning_customer_history' (FOLLOWS_CUSTOMER_HISTORY). Param: link_type ('all'|'related_issues'|'similar_requests'|'returning_customer_history'), limit (int).",
        "defaults": {"link_type": "all", "limit": 20},
        "cypher_map": {
            "related_issues": """
                MATCH (i1:Issue)-[rel:RELATED_TO]->(i2:Issue)
                RETURN 'RELATED_TO' AS link_type, i1.slug AS source, i1.title AS source_title,
                       i2.slug AS target, i2.title AS target_title,
                       rel.similarity AS similarity, rel.status AS status
                ORDER BY similarity DESC
                LIMIT $limit
            """,
            "similar_requests": """
                MATCH (c1:Customer)-[:SUBMITTED]->(r1:Request)-[rel:SIMILAR_REQUEST]->(r2:Request)<-[:SUBMITTED]-(c2:Customer)
                OPTIONAL MATCH (r1)-[:REPORTS]->(i1:Issue)
                OPTIONAL MATCH (r2)-[:REPORTS]->(i2:Issue)
                RETURN 'SIMILAR_REQUEST' AS link_type, r1.request_id AS source_req, c1.id AS source_customer, i1.slug AS source_issue,
                       r2.request_id AS target_req, c2.id AS target_customer, i2.slug AS target_issue,
                       rel.similarity AS similarity, rel.scope AS scope
                ORDER BY similarity DESC
                LIMIT $limit
            """,
            "returning_customer_history": """
                MATCH (r1:Request)-[rel:FOLLOWS_CUSTOMER_HISTORY]->(r2:Request)
                OPTIONAL MATCH (r1)-[:REPORTS]->(i1:Issue)
                OPTIONAL MATCH (r2)-[:REPORTS]->(i2:Issue)
                RETURN 'FOLLOWS_CUSTOMER_HISTORY' AS link_type, rel.customer_id AS customer_id,
                       r1.request_id AS current_request, i1.slug AS current_issue, r1.created_day AS current_day,
                       r2.request_id AS prior_request, i2.slug AS prior_issue, r2.created_day AS prior_day,
                       rel.similarity AS similarity
                ORDER BY similarity DESC
                LIMIT $limit
            """,
        },
    },
    "customer_journey": {
        "description": "Retrieve full chronological support history across all conversations for a specific customer_id. Required param: customer_id (str).",
        "defaults": {"customer_id": ""},
        "cypher": """
            MATCH (cu:Customer {id: $customer_id})-[:SUBMITTED]->(r:Request)
            OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
            OPTIONAL MATCH (r)-[h:HANDLED_WITH]->(res:Resolution)
            OPTIONAL MATCH (r)-[:EXPRESSED]->(fb:Feedback)
            OPTIONAL MATCH (r)-[f:FOLLOWS_CUSTOMER_HISTORY]->(prior:Request)
            RETURN cu.id AS customer_id,
                   r.request_id AS request_id,
                   r.conversation_id AS conversation_id,
                   r.created_at AS created_at,
                   r.created_day AS created_day,
                   r.intent AS intent,
                   r.status AS status,
                   r.severity AS severity,
                   r.escalation AS escalation,
                   r.customer_satisfaction AS satisfaction,
                   r.query_text AS query_text,
                   collect(DISTINCT i.slug) AS issues,
                   collect(DISTINCT {actor: h.actor_type, outcome: h.outcome, summary: res.summary})[0..2] AS resolution,
                   collect(DISTINCT fb.summary) AS feedback,
                   collect(DISTINCT prior.request_id) AS follows_prior_requests
            ORDER BY r.created_at ASC
        """,
    },
    "multi_issue_returning_customers": {
        "description": "List customers who opened multiple conversations and experienced multiple distinct issues, with counts and satisfaction summary. Optional filters: min_conversations (int), min_issues (int), limit (int).",
        "defaults": {"min_conversations": 2, "min_issues": 2, "limit": 20},
        "cypher": """
            MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[:REPORTS]->(i:Issue)
            WITH cu,
                 count(DISTINCT r.conversation_id) AS conv_count,
                 count(DISTINCT r.request_id) AS req_count,
                 count(DISTINCT i.slug) AS issue_count,
                 count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                 collect(DISTINCT i.slug) AS issue_slugs,
                 collect(DISTINCT r.customer_satisfaction) AS satisfactions
            WHERE conv_count >= $min_conversations AND issue_count >= $min_issues
            RETURN cu.id AS customer_id,
                   conv_count,
                   req_count,
                   issue_count,
                   escalated_count,
                   issue_slugs,
                   satisfactions
            ORDER BY issue_count DESC, escalated_count DESC
            LIMIT $limit
        """,
    },
    "weekly_issue_trends": {
        "description": "Show week-by-week (created_week) request & escalation volume per normalized Issue. Optional filter: limit (int).",
        "defaults": {"limit": 30},
        "cypher": """
            MATCH (r:Request)-[:REPORTS]->(i:Issue)
            RETURN r.created_week AS week,
                   i.slug AS issue_slug,
                   i.category AS category,
                   count(DISTINCT r.request_id) AS request_count,
                   count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count
            ORDER BY week ASC, request_count DESC
            LIMIT $limit
        """,
    },
}


def build_primitives_catalog_text() -> str:
    lines = ["Deterministic Cypher Primitives (prefer these over writing raw Cypher):"]
    for name, spec in PRIMITIVES.items():
        lines.append(f"- `{name}` (defaults: {spec['defaults']}): {spec['description']}")
    return "\n".join(lines)


def execute_cypher_primitive(
    graph_pool: Any,
    company_id: str,
    primitive_name: str,
    raw_params: dict[str, Any] | None = None,
) -> Any:
    """Resolve and execute a vetted parameterized Cypher primitive for `company_id`."""
    if primitive_name not in PRIMITIVES:
        raise ValueError(
            f"Unknown Cypher primitive '{primitive_name}'. Allowed: {list(PRIMITIVES.keys())}"
        )

    spec = PRIMITIVES[primitive_name]
    merged = dict(spec.get("defaults") or {})
    for k, v in (raw_params or {}).items():
        if k in merged and v is not None:
            merged[k] = v

    if primitive_name == "cross_conversation_links":
        link_type = str(merged.get("link_type") or "all")
        cmap = spec["cypher_map"]
        if link_type == "all":
            return {
                name: graph_pool.readonly_cypher(company_id, q, {"limit": merged["limit"]})
                for name, q in cmap.items()
            }
        if link_type not in cmap:
            raise ValueError(
                f"Invalid link_type '{link_type}'. Choose from all or {list(cmap.keys())}"
            )
        return graph_pool.readonly_cypher(
            company_id,
            cmap[link_type],
            {"limit": merged["limit"]},
        )

    return graph_pool.readonly_cypher(company_id, spec["cypher"], merged)
