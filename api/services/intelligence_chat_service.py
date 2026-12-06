"""
Admin Intelligence Service: Overview, Retrieval Chat Agent, and KB Draft Generator.

Retrieval flow enforced in Admin Chat:
  1. `get_support_metrics` — exact Postgres SQL totals/rates
  2. `graphrag_search_and_expand` — RelateDB hybrid RRF vector+fulltext -> 1-hop traversal
  3. `run_cypher_primitive` — 9 deterministic parameterized Cypher primitives
  4. `run_custom_read_only_cypher` — read-only Cypher fallback against Schema v1.1
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from customer_support.api.services.cypher_primitives import (
    SCHEMA_DOC,
    build_primitives_catalog_text,
    execute_cypher_primitive,
)
from customer_support.api.services.graph_engine import TenantRelateActorPool
from customer_support.api.services.intelligence_extractor import (
    ensure_company_graph_ready,
    get_subgraph_job_counts,
    list_completed_subgraphs,
    scrub_pii,
)

logger = logging.getLogger(__name__)


def _get_llm_model() -> str:
    return os.getenv("LLM_MODEL", "gpt-5-mini-1")


def _get_default_llm_client() -> Any:
    from customer_support.llm import openai_client

    return openai_client


def _get_company_sql_metrics(pool, company_id: str) -> dict[str, Any]:
    out = {
        "company_id": company_id,
        "total_conversations": 0,
        "resolved_conversations": 0,
        "escalated_conversations": 0,
        "total_terminal_requests": 0,
        "escalated_requests": 0,
        "active_kb_documents": 0,
    }
    if not pool or not hasattr(pool, "connection"):
        return out
    try:
        with pool.connection() as conn:
            conv_row = conn.execute(
                """
                SELECT
                    count(*) AS total_conversations,
                    count(*) FILTER (WHERE status = 'completed') AS resolved_conversations,
                    count(*) FILTER (WHERE status = 'escalated') AS escalated_conversations
                FROM public.conversation_ownership
                WHERE company_id = %s;
                """,
                (company_id,),
            ).fetchone()
            if conv_row:
                out["total_conversations"] = int(conv_row.get("total_conversations") or 0)
                out["resolved_conversations"] = int(conv_row.get("resolved_conversations") or 0)
                out["escalated_conversations"] = int(conv_row.get("escalated_conversations") or 0)

            req_row = conn.execute(
                """
                SELECT
                    count(*) FILTER (WHERE cr.status IN ('completed', 'escalated')) AS total_terminal_requests,
                    count(*) FILTER (WHERE cr.status = 'escalated') AS escalated_requests
                FROM public.conversation_requests cr
                JOIN public.conversation_ownership co
                  ON co.conversation_id = cr.conversation_id
                WHERE co.company_id = %s;
                """,
                (company_id,),
            ).fetchone()
            if req_row:
                out["total_terminal_requests"] = int(req_row.get("total_terminal_requests") or 0)
                out["escalated_requests"] = int(req_row.get("escalated_requests") or 0)

            doc_row = conn.execute(
                """
                SELECT count(*) AS cnt
                FROM public.company_documents
                WHERE company_id = %s AND active = true;
                """,
                (company_id,),
            ).fetchone()
            if doc_row:
                out["active_kb_documents"] = int(doc_row.get("cnt") or 0)
    except Exception as exc:
        logger.debug("SQL metrics lookup skipped for %s: %s", company_id, exc)
    return out


def get_intelligence_overview(
    pool,
    graph_pool: TenantRelateActorPool,
    company_id: str,
) -> dict[str, Any]:
    ensure_company_graph_ready(pool, graph_pool, company_id)
    job_counts = get_subgraph_job_counts(pool, company_id)
    graph_stats = graph_pool.summary(company_id)

    top_issues = execute_cypher_primitive(graph_pool, company_id, "top_issues_breakdown", {"limit": 10})
    feature_friction = execute_cypher_primitive(graph_pool, company_id, "feature_friction_ranking", {"limit": 10})
    knowledge_gaps = execute_cypher_primitive(graph_pool, company_id, "knowledge_gaps_summary", {"limit": 10})
    user_info_gaps = execute_cypher_primitive(graph_pool, company_id, "user_info_gaps_summary", {"limit": 10})
    kb_audit = execute_cypher_primitive(graph_pool, company_id, "kb_escalation_audit", {"limit": 10})

    return {
        "company_id": company_id,
        "graph_stats": graph_stats,
        "job_counts": job_counts,
        "top_issues": top_issues if isinstance(top_issues, list) else [],
        "feature_friction": feature_friction if isinstance(feature_friction, list) else [],
        "knowledge_gaps": knowledge_gaps if isinstance(knowledge_gaps, list) else [],
        "user_info_gaps": user_info_gaps if isinstance(user_info_gaps, list) else [],
        "kb_audit": kb_audit if isinstance(kb_audit, list) else [],
    }


def _collect_cited_requests(obj: Any, seen: dict[str, dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        req_id = obj.get("request_id")
        if isinstance(req_id, str) and req_id.strip():
            rid = req_id.strip()
            existing = seen.get(rid, {"request_id": rid})
            for k in ("conversation_id", "summary", "severity", "escalation", "created_day"):
                if obj.get(k) is not None and not existing.get(k):
                    existing[k] = obj[k]
            seen[rid] = existing
        for val in obj.values():
            _collect_cited_requests(val, seen)
    elif isinstance(obj, list):
        for item in obj:
            _collect_cited_requests(item, seen)


def _enrich_cited_conversation_ids(pool, cited: list[dict[str, Any]]) -> list[dict[str, Any]]:
    missing = [c["request_id"] for c in cited if not c.get("conversation_id")]
    if not missing or not pool or not hasattr(pool, "connection"):
        return cited
    try:
        with pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT request_id::text AS request_id,
                       conversation_id::text AS conversation_id
                FROM public.conversation_requests
                WHERE request_id::text = ANY(%s);
                """,
                (missing,),
            ).fetchall()
        by_req = {str(r["request_id"]): str(r["conversation_id"]) for r in (rows or [])}
        for item in cited:
            if not item.get("conversation_id") and item["request_id"] in by_req:
                item["conversation_id"] = by_req[item["request_id"]]
    except Exception:
        pass
    return cited


def _build_chat_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "get_support_metrics",
                "description": "Get exact PostgreSQL counts for conversations, terminal requests, escalations, and active KB documents for this company.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "graphrag_search_and_expand",
                "description": (
                    "ALWAYS start here for semantic/topic questions. Searches RelateDB using hybrid Vector+Fulltext RRF "
                    "on a node label and expands 1-hop neighborhoods (Issues, Features, KnowledgeGaps, Resolutions, Requests, RELATED_TO)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Natural-language search text"},
                        "label": {
                            "type": "string",
                            "enum": ["Issue", "Feature", "KnowledgeGap", "UserInfoGap", "Resolution", "Feedback", "Request"],
                            "default": "Issue",
                        },
                        "limit": {"type": "integer", "default": 5},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_cypher_primitive",
                "description": "Run one of the pre-tested parameterized deterministic Cypher primitives for rankings, breakdowns, trends, or audits.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "primitive_name": {
                            "type": "string",
                            "enum": [
                                "top_issues_breakdown",
                                "feature_friction_ranking",
                                "kb_escalation_audit",
                                "knowledge_gaps_summary",
                                "user_info_gaps_summary",
                                "issue_deep_dive",
                                "cross_conversation_links",
                                "customer_journey",
                                "multi_issue_returning_customers",
                                "weekly_issue_trends",
                            ],
                        },
                        "params": {
                            "type": "object",
                            "description": "Typed parameter overrides matching the chosen primitive's optional filters.",
                        },
                    },
                    "required": ["primitive_name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_custom_read_only_cypher",
                "description": "Fallback ONLY if no primitive fits the question. Runs a read-only Cypher query against the finalized company graph schema.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Read-only MATCH/RETURN Cypher query"},
                        "params": {"type": "object"},
                    },
                    "required": ["query"],
                },
            },
        },
    ]


def answer_intelligence_query(
    pool,
    graph_pool: TenantRelateActorPool,
    company_id: str,
    *,
    query: str,
    history: list[dict[str, str]] | None = None,
    llm_client: Any = None,
) -> dict[str, Any]:
    ensure_company_graph_ready(pool, graph_pool, company_id)
    graph_stats = graph_pool.summary(company_id)

    primitives_catalog = build_primitives_catalog_text()
    system_prompt = (
        f"You are Relay's Support Intelligence Analyst for company `{company_id}`.\n"
        "You answer product, engineering, CX, and KB-leadership questions strictly grounded in the "
        "company's Support Intelligence Knowledge Graph and exact PostgreSQL support metrics.\n\n"
        "Retrieval discipline:\n"
        "1. Prefer `graphrag_search_and_expand` first to discover exact Issue/Feature/KnowledgeGap slugs before parameterized queries.\n"
        "2. Prefer `run_cypher_primitive` over writing custom Cypher whenever a primitive covers the question.\n"
        "3. Use `get_support_metrics` whenever citing exact overall totals or resolution/escalation rates.\n"
        "4. Use `run_custom_read_only_cypher` ONLY when no primitive can answer the question.\n"
        "5. Never fabricate numbers, slugs, or request IDs.\n\n"
        "Output formatting rules (STRICT):\n"
        "- Format every answer as clean, scannable GitHub-flavored Markdown — NEVER output unstyled plain-text paragraphs or run-on blocks.\n"
        "- Start with `### Summary` followed by 1-2 crisp sentences with bold headline metrics.\n"
        "- Organize details using `###` section headings (e.g., `### Root Causes`, `### Knowledge Gaps`, `### Recommended Actions`) separated by blank lines.\n"
        "- Use bullet lists (`- **Item:** explanation`) or a compact Markdown table when comparing multiple issues, features, or gaps.\n"
        "- Refer to entities cleanly in backticks (e.g., `` `login-failure-account-access` ``) and use short 8-char request prefixes if mentioning examples — do NOT paste long UUID lists or internal tool function names like `(Source: top_issues_breakdown)` in the prose (the UI renders tool traces and clickable request links automatically).\n\n"
        f"{SCHEMA_DOC}\n\n"
        f"Deterministic Cypher Primitives:\n{primitives_catalog}"
    )

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for item in (history or [])[-8:]:
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and content:
            messages.append({"role": role, "content": str(content)})
    messages.append({"role": "user", "content": query})

    client = llm_client or _get_default_llm_client()
    tools = _build_chat_tools()
    tool_trace: list[dict[str, Any]] = []
    cited_map: dict[str, dict[str, Any]] = {}
    final_answer = ""

    def _exec_tool(name: str, args: dict[str, Any]) -> Any:
        if name == "get_support_metrics":
            return _get_company_sql_metrics(pool, company_id)
        if name == "graphrag_search_and_expand":
            return graph_pool.graphrag_search_and_expand(
                company_id,
                query=str(args.get("query") or query),
                label=str(args.get("label") or "Issue"),
                limit=int(args.get("limit") or 5),
            )
        if name == "run_cypher_primitive":
            return execute_cypher_primitive(
                graph_pool,
                company_id,
                str(args.get("primitive_name") or ""),
                args.get("params") if isinstance(args.get("params"), dict) else {},
            )
        if name == "run_custom_read_only_cypher":
            return graph_pool.readonly_cypher(
                company_id,
                str(args.get("query") or ""),
                args.get("params") if isinstance(args.get("params"), dict) else {},
            )
        raise ValueError(f"Unknown tool: {name}")

    for _turn in range(6):
        resp = client.chat.completions.create(
            model=_get_llm_model(),
            messages=messages,
            tools=tools,
            tool_choice="auto",
        )
        msg = resp.choices[0].message
        tool_calls = getattr(msg, "tool_calls", None) or []

        if not tool_calls:
            final_answer = msg.content or ""
            break

        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments or "{}",
                        },
                    }
                    for tc in tool_calls
                ],
            }
        )

        for tc in tool_calls:
            fn_name = tc.function.name
            try:
                fn_args = json.loads(tc.function.arguments or "{}")
                if not isinstance(fn_args, dict):
                    fn_args = {}
            except Exception:
                fn_args = {}

            err_text: str | None = None
            try:
                res = _exec_tool(fn_name, fn_args)
                _collect_cited_requests(res, cited_map)
                serialized = json.dumps(res, ensure_ascii=False, default=str)
                summary = (
                    f"{len(res)} rows"
                    if isinstance(res, list)
                    else f"{len(res.get('matches', []))} matches"
                    if isinstance(res, dict) and "matches" in res
                    else "ok"
                )
            except Exception as exc:
                err_text = str(exc)
                serialized = json.dumps({"error": err_text})
                summary = "error"

            tool_trace.append(
                {
                    "tool": fn_name,
                    "args": fn_args,
                    "summary": summary,
                    "error": err_text,
                }
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": serialized[:12000],
                }
            )
    else:
        resp = client.chat.completions.create(
            model=_get_llm_model(),
            messages=messages,
        )
        final_answer = resp.choices[0].message.content or ""

    cited_list = _enrich_cited_conversation_ids(pool, list(cited_map.values())[:20])
    return {
        "answer": final_answer or "Unable to synthesize an answer from the current support graph.",
        "tool_trace": tool_trace,
        "cited_requests": cited_list,
        "graph_stats": graph_stats,
    }


def generate_kb_draft(
    pool,
    graph_pool: TenantRelateActorPool,
    company_id: str,
    *,
    issue_slug: str,
    gap_slug: str | None = None,
    extra_context: str | None = None,
    llm_client: Any = None,
) -> dict[str, Any]:
    ensure_company_graph_ready(pool, graph_pool, company_id)

    deep_dive = execute_cypher_primitive(
        graph_pool,
        company_id,
        "issue_deep_dive",
        {"issue_slug": issue_slug, "limit": 15},
    )
    audit = execute_cypher_primitive(
        graph_pool,
        company_id,
        "kb_escalation_audit",
        {"limit": 10},
    )

    if isinstance(deep_dive, dict):
        evidence_rows = deep_dive.get("requests") or []
    elif isinstance(deep_dive, list):
        evidence_rows = deep_dive
    else:
        evidence_rows = []
    evidence_count = len(evidence_rows)

    title = f"KB Update: {issue_slug.replace('-', ' ').title()}"
    prompt = (
        "You are a Technical Documentation Engineer for Relay Customer Support.\n"
        "Write a concise, production-ready Knowledge Base section in Markdown that fixes the recurring customer "
        "confusion and prevents needless escalations.\n"
        "Include:\n"
        "1. Clear title & symptom summary\n"
        "2. Step-by-step resolution / policy rules\n"
        "3. Common edge cases & when human escalation IS still required\n"
        "Never include any customer PII.\n"
    )
    context_payload = {
        "company_id": company_id,
        "issue_slug": issue_slug,
        "gap_slug": gap_slug,
        "extra_context": scrub_pii(extra_context or ""),
        "issue_deep_dive": deep_dive,
        "kb_escalation_audit": audit,
    }

    markdown = ""
    client = llm_client or _get_default_llm_client()
    try:
        resp = client.chat.completions.create(
            model=_get_llm_model(),
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(context_payload, ensure_ascii=False, default=str)[:12000]},
            ],
        )
        markdown = (resp.choices[0].message.content or "").strip()
    except Exception as exc:
        logger.warning("LLM KB draft failed for %s/%s: %s", company_id, issue_slug, exc)

    if not markdown:
        markdown = (
            f"# {title}\n\n"
            f"## Overview\nAddresses recurring support requests linked to `{issue_slug}`"
            + (f" and knowledge gap `{gap_slug}`." if gap_slug else ".")
            + f"\n\n## Observed Evidence ({evidence_count} cases)\n"
            + "\n".join(
                f"- {scrub_pii(r.get('summary') or r.get('request_id') or '')}"
                for r in evidence_rows[:5]
                if isinstance(r, dict)
            )
            + "\n\n## Recommended Guidance\nDocument the verified prerequisites, exact UI navigation steps, and clear escalation criteria.\n"
        )

    return {
        "issue_slug": issue_slug,
        "gap_slug": gap_slug,
        "title": title,
        "markdown": markdown,
        "evidence_count": evidence_count,
    }


def rebuild_or_sync_company_intelligence(
    pool,
    graph_pool: TenantRelateActorPool,
    company_id: str,
    *,
    limit: int = 50,
    rebuild: bool = False,
    reextract: bool = False,
    llm_client: Any = None,
) -> dict[str, Any]:
    from customer_support.api.services.intelligence_extractor import (
        backfill_company_requests,
        mark_company_subgraphs_pending,
    )

    rebuilt = False
    if reextract:
        mark_company_subgraphs_pending(pool, company_id)
        if rebuild:
            graph_pool.reset_company_graph(company_id)
            rebuilt = True
    elif rebuild:
        subgraphs = list_completed_subgraphs(pool, company_id)
        graph_pool.rebuild_company_graph(company_id, subgraphs)
        rebuilt = True
    sync_stats = backfill_company_requests(
        pool,
        graph_pool,
        company_id,
        limit=limit,
        llm_client=llm_client,
    )
    job_counts = get_subgraph_job_counts(pool, company_id)
    graph_stats = graph_pool.summary(company_id)
    return {
        "company_id": company_id,
        "processed": sync_stats["processed"],
        "succeeded": sync_stats["succeeded"],
        "failed": sync_stats["failed"],
        "rebuilt": rebuilt,
        "job_counts": job_counts,
        "graph_stats": graph_stats,
    }
