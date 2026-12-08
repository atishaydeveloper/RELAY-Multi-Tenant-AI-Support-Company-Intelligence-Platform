import hashlib
import json
import math
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from customer_support.api.routes.admin import (
    get_company_intelligence_overview,
    get_company_intelligence_subgraph,
    post_company_intelligence_chat,
    post_company_intelligence_kb_draft,
    post_company_intelligence_sync,
    router as admin_router,
)
from customer_support.api.schemas.intelligence import (
    IntelligenceChatRequest,
    IntelligenceSyncRequest,
    KbDraftRequest,
)
from customer_support.api.services.auth import require_company_admin
from customer_support.api.services.cypher_primitives import (
    PRIMITIVES,
    execute_cypher_primitive,
)
from customer_support.api.services.graph_engine import (
    VECTOR_DIMENSIONS,
    AzureEmbeddingService,
    TenantRelateActorPool,
)
from customer_support.api.services.intelligence_chat_service import (
    answer_intelligence_query,
    generate_kb_draft,
)
from customer_support.api.services.intelligence_extractor import (
    _assemble_subgraph_json,
    anonymize_customer_id,
    project_request_to_graph,
    schedule_startup_backfill,
    scrub_pii,
)


def _deterministic_3072_embed(texts: list[str]) -> list[list[float]]:
    """Produce deterministic 3072-d unit vectors with controllable topic similarity."""
    vectors: list[list[float]] = []
    topic_buckets = {
        "invoice": [0, 1, 2, 3, 4],
        "gst": [0, 1, 2, 3, 4],
        "billing": [0, 1, 2, 3, 4],
        "pdf": [0, 1, 2, 3, 4],
        "login": [20, 21, 22, 23],
        "sso": [20, 21, 22, 23],
        "oauth": [20, 21, 22, 23],
        "export": [40, 41, 42, 43],
        "csv": [40, 41, 42, 43],
    }
    for text in texts:
        vec = [0.0] * VECTOR_DIMENSIONS
        lower = text.lower()
        matched = False
        for kw, dims in topic_buckets.items():
            if kw in lower:
                matched = True
                for d in dims:
                    vec[d] += 1.0
        if not matched:
            digest = hashlib.sha256(lower.encode("utf-8")).digest()
            for i in range(8):
                idx = 100 + (digest[i] % 200)
                vec[idx] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        vectors.append([v / norm for v in vec])
    return vectors


def _make_fake_pool(company_id: str = "acme") -> MagicMock:
    """Mock psycopg-like pool that returns synthetic rows for Postgres calls."""
    pool = MagicMock()
    conn = MagicMock()

    def _execute(sql: str, params=None):
        cursor = MagicMock()
        s = " ".join(sql.split()).lower()
        if "from public.companies" in s:
            comp_row = {
                "id": company_id,
                "name": "Acme Corp",
                "domain": "acme.test",
                "index": "acme-index",
            }
            cursor.fetchone.return_value = comp_row
            cursor.fetchall.return_value = [comp_row]
        elif "from public.support_intelligence_subgraphs" in s and "group by status" in s:
            cursor.fetchall.return_value = [
                {"status": "completed", "cnt": 3, "max_updated": "2026-12-06T00:00:00Z"}
            ]
        elif "from public.support_intelligence_subgraphs" in s:
            cursor.fetchall.return_value = []
        elif "count(*) filter" in s and "from public.conversation_ownership" in s:
            cursor.fetchone.return_value = {
                "total_conversations": 5,
                "resolved_conversations": 3,
                "escalated_conversations": 2,
            }
        elif "count(*) filter" in s and "from public.conversation_requests" in s:
            cursor.fetchone.return_value = {
                "total_terminal_requests": 5,
                "escalated_requests": 2,
            }
        elif "from public.conversation_requests" in s and "any(%s)" in s:
            cursor.fetchall.return_value = [
                {"request_id": "req-1", "conversation_id": "conv-1"},
                {"request_id": "req-2", "conversation_id": "conv-2"},
            ]
        elif "from public.conversation_requests" in s:
            cursor.fetchone.return_value = {"total_req": 3}
            cursor.fetchall.return_value = []
        elif "from public.company_documents" in s:
            cursor.fetchone.return_value = {"cnt": 4}
        else:
            cursor.fetchone.return_value = None
            cursor.fetchall.return_value = []
        return cursor

    conn.execute.side_effect = _execute
    cm = MagicMock()
    cm.__enter__.return_value = conn
    cm.__exit__.return_value = False
    pool.connection.return_value = cm
    return pool


def _sample_subgraphs(company_id: str = "acme") -> list[dict]:
    s1 = _assemble_subgraph_json(
        company_id=company_id,
        company_name="Acme Corp",
        company_domain="acme.test",
        request_id="req-1",
        conversation_id="conv-1",
        customer_id=anonymize_customer_id("user-alice"),
        created_at="2026-12-01T10:00:00Z",
        query_text="Invoice GST PDF download gives 500 error for alice@acme.test",
        messages=[{"role": "user", "content": "Invoice GST PDF download fails"}],
        diagnostics={
            "intent": "billing_bug",
            "status": "escalated",
            "severity": 5,
            "action": "escalate",
            "resolution_status": "escalated",
            "customer_satisfaction": "dissatisfied",
            "escalation": True,
            "customer_effort": "high",
            "evidence": [
                {
                    "chunk_id": "doc1:p4",
                    "document_id": "doc-billing",
                    "document_title": "Billing FAQ",
                    "section": "Invoices",
                    "pages": "4",
                    "kb_version": "1.0",
                    "relevance": 0.42,
                    "applicability": "partial",
                    "validation_status": "insufficient",
                }
            ],
        },
        extracted={
            "summary": "GST invoice PDF download returns 500",
            "issues": [
                {
                    "slug": "gst-invoice-pdf-500",
                    "title": "GST Invoice PDF 500 Error",
                    "category": "bug",
                    "issue_type": "product_defect",
                    "owner_team": "billing-eng",
                    "description": "Downloading GST invoice PDF fails with 500",
                    "status": "open",
                    "confidence": 0.95,
                    "evidence": "Invoice GST PDF gives 500",
                }
            ],
            "features": [
                {
                    "slug": "invoice-pdf-export",
                    "name": "Invoice PDF Export",
                    "area": "billing",
                    "flow_stage": "checkout",
                    "owner_team": "billing-eng",
                    "description": "Download GST compliant PDF invoices",
                    "confidence": 0.9,
                    "evidence": "Invoice GST PDF",
                },
                {
                    "slug": "general-inquiry",
                    "name": "General Inquiry",
                    "area": "general",
                },
            ],
            "kb_gaps": [
                {
                    "slug": "gst-pdf-error-codes",
                    "description": "No KB troubleshooting for GST invoice 500 errors",
                    "gap_type": "missing_doc",
                    "confidence": 0.9,
                }
            ],
            "user_info_gaps": [
                {
                    "slug": "missing-invoice-id-from-reply",
                    "description": "Customer did not provide invoice number when asked",
                    "gap_category": "missing_troubleshooting_detail",
                    "reply_pattern": "partial_reply",
                    "reply_quality": "partial",
                    "confidence": 0.85,
                }
            ],
            "resolution": {
                "slug": "escalated-gst-pdf",
                "summary": "Escalated to billing engineering",
                "actor_type": "human_escalation",
                "outcome": "escalated",
                "resolution_confirmed": False,
            },
            "feedback": [
                {
                    "slug": "gst-export-blocker",
                    "kind": "complaint",
                    "summary": "Cannot submit monthly GST filing without invoice PDF",
                    "confidence": 0.9,
                    "evidence": "Blocked on filing",
                }
            ],
            "issue_affects_feature": [
                {"issue_slug": "gst-invoice-pdf-500", "feature_slug": "invoice-pdf-export", "confidence": 0.9, "status": "open"}
            ],
        },
    )

    s2 = _assemble_subgraph_json(
        company_id=company_id,
        company_name="Acme Corp",
        company_domain="acme.test",
        request_id="req-2",
        conversation_id="conv-2",
        customer_id=anonymize_customer_id("user-alice"),
        created_at="2026-12-03T11:00:00Z",
        query_text="SSO OAuth login loops back to login screen",
        messages=[{"role": "user", "content": "SSO login loops"}],
        diagnostics={
            "intent": "login_issue",
            "status": "completed",
            "severity": 3,
            "action": "respond",
            "resolution_status": "resolved",
            "customer_satisfaction": "satisfied",
            "escalation": False,
            "customer_effort": "low",
        },
        extracted={
            "summary": "Customer fixed SSO login cookie mismatch",
            "issues": [
                {
                    "slug": "sso-redirect-loop",
                    "title": "SSO Redirect Loop",
                    "category": "account_access",
                    "issue_type": "ux_confusion",
                    "owner_team": "auth",
                    "description": "SSO login loops when third-party cookies are blocked",
                    "status": "resolved",
                    "confidence": 0.9,
                    "evidence": "SSO loops",
                }
            ],
            "features": [
                {
                    "slug": "sso-login",
                    "name": "SSO Login",
                    "area": "auth",
                    "flow_stage": "onboarding",
                    "owner_team": "auth",
                    "description": "Enterprise OAuth SSO login",
                }
            ],
            "gaps": [],
            "resolution": {
                "slug": "resolved-sso-cookies",
                "summary": "Resolved by allowing auth domain cookies",
                "actor_type": "ai_assistant",
                "outcome": "resolved",
                "resolution_confirmed": True,
            },
            "feedback": [],
            "issue_affects_feature": [],
        },
    )

    s3 = _assemble_subgraph_json(
        company_id=company_id,
        company_name="Acme Corp",
        company_domain="acme.test",
        request_id="req-3",
        conversation_id="conv-3",
        customer_id=anonymize_customer_id("user-bob"),
        created_at="2026-12-04T15:00:00Z",
        query_text="Billing invoice PDF export shows blank tax breakdown",
        messages=[{"role": "user", "content": "Billing PDF tax breakdown blank"}],
        diagnostics={
            "intent": "billing_bug",
            "status": "escalated",
            "severity": 4,
            "action": "escalate",
            "resolution_status": "escalated",
            "customer_satisfaction": "dissatisfied",
            "escalation": True,
            "customer_effort": "high",
        },
        extracted={
            "summary": "Billing invoice PDF omits GST tax breakdown",
            "issues": [
                {
                    "slug": "billing-pdf-missing-tax",
                    "title": "Billing PDF Missing Tax Breakdown",
                    "category": "billing",
                    "issue_type": "product_defect",
                    "owner_team": "billing-eng",
                    "description": "Invoice PDF export omits tax rows",
                    "status": "open",
                    "confidence": 0.9,
                    "evidence": "Blank tax breakdown",
                }
            ],
            "features": [
                {
                    "slug": "invoice-pdf-export",
                    "name": "Invoice PDF Export",
                    "area": "billing",
                    "flow_stage": "checkout",
                    "owner_team": "billing-eng",
                    "description": "Download GST compliant PDF invoices",
                }
            ],
            "gaps": [
                {
                    "slug": "gst-pdf-error-codes",
                    "description": "No KB troubleshooting for GST invoice 500 errors",
                    "gap_type": "missing_doc",
                }
            ],
            "resolution": {
                "slug": "escalated-gst-pdf",
                "summary": "Escalated to billing engineering",
                "actor_type": "human_escalation",
                "outcome": "escalated",
                "resolution_confirmed": False,
            },
            "feedback": [],
            "issue_affects_feature": [],
        },
    )
    return [s1, s2, s3]


class TestSupportIntelligence(unittest.TestCase):
    def _new_pool(self, *, in_memory: bool = True, base_dir: str | None = None) -> TenantRelateActorPool:
        emb = AzureEmbeddingService(vector_dim=VECTOR_DIMENSIONS, embed_fn=_deterministic_3072_embed)
        return TenantRelateActorPool(base_dir=base_dir, embedding_service=emb, in_memory=in_memory)

    def test_pii_redaction_and_generic_feature_guard(self):
        raw_text = "Contact me at Alice.Smith@Company.io with Bearer abcdef123456.token"
        scrubbed = scrub_pii(raw_text)
        self.assertNotIn("Alice.Smith@Company.io", scrubbed)
        self.assertNotIn("abcdef123456", scrubbed)
        self.assertIn("[REDACTED_EMAIL]", scrubbed)

        subs = _sample_subgraphs("acme")
        dumped = json.dumps(subs[0])
        self.assertNotIn("alice@acme.test", dumped)
        self.assertNotIn("user-alice", dumped)
        self.assertIn(anonymize_customer_id("user-alice"), dumped)
        feature_slugs = [
            n["properties"]["slug"]
            for n in subs[0]["nodes"]
            if n["label"] == "Feature"
        ]
        self.assertIn("invoice-pdf-export", feature_slugs)
        self.assertNotIn("general-inquiry", feature_slugs)

    def test_all_nine_cypher_primitives_and_crosslinks(self):
        graph_pool = self._new_pool(in_memory=True)
        try:
            subs = _sample_subgraphs("acme")
            for sub in subs:
                res = graph_pool.ingest_subgraph_and_crosslink("acme", sub)
                self.assertGreater(res["nodes_written"], 0)

            summary = graph_pool.summary("acme")
            self.assertGreater(summary["total_nodes"], 5)
            # RAG cross-link between gst-invoice-pdf-500 and billing-pdf-missing-tax
            self.assertGreater(summary["edges_by_type"].get("RELATED_TO", 0), 0)

            top_all = execute_cypher_primitive(graph_pool, "acme", "top_issues_breakdown", {"limit": 10})
            self.assertEqual(len(top_all), 3)

            top_esc = execute_cypher_primitive(
                graph_pool,
                "acme",
                "top_issues_breakdown",
                {"escalated_only": True, "limit": 10},
            )
            esc_slugs = {r["issue_slug"] for r in top_esc}
            self.assertEqual(esc_slugs, {"gst-invoice-pdf-500", "billing-pdf-missing-tax"})

            friction = execute_cypher_primitive(graph_pool, "acme", "feature_friction_ranking", {"limit": 10})
            self.assertEqual(friction[0]["feature_slug"], "invoice-pdf-export")
            self.assertEqual(friction[0]["total_requests"], 2)

            audit = execute_cypher_primitive(graph_pool, "acme", "kb_escalation_audit", {"limit": 10})
            self.assertGreaterEqual(len(audit), 1)

            gaps = execute_cypher_primitive(graph_pool, "acme", "knowledge_gaps_summary", {"limit": 10})
            self.assertEqual(gaps[0]["gap_slug"], "gst-pdf-error-codes")
            self.assertEqual(gaps[0]["total_requests"], 2)

            user_gaps = execute_cypher_primitive(graph_pool, "acme", "user_info_gaps_summary", {"limit": 10})
            self.assertEqual(len(user_gaps), 1)
            self.assertEqual(user_gaps[0]["gap_slug"], "missing-invoice-id-from-reply")
            self.assertEqual(user_gaps[0]["reply_pattern"], "partial_reply")

            deep = execute_cypher_primitive(
                graph_pool, "acme", "issue_deep_dive", {"issue_slug": "gst-invoice-pdf-500"}
            )
            self.assertIsInstance(deep, list)
            self.assertEqual(len(deep), 1)
            self.assertEqual(deep[0]["request_id"], "req-1")
            self.assertIn("missing-invoice-id-from-reply", deep[0]["user_info_gaps"])

            links = execute_cypher_primitive(graph_pool, "acme", "cross_conversation_links", {"limit": 10})
            self.assertGreaterEqual(len(links["related_issues"]), 1)

            cust_id = anonymize_customer_id("user-alice")
            journey = execute_cypher_primitive(graph_pool, "acme", "customer_journey", {"customer_id": cust_id})
            self.assertEqual(len(journey), 2)

            returning = execute_cypher_primitive(
                graph_pool,
                "acme",
                "multi_issue_returning_customers",
                {"min_conversations": 2, "min_issues": 2, "limit": 10},
            )
            self.assertEqual(len(returning), 1)
            self.assertEqual(returning[0]["customer_id"], cust_id)

            trends = execute_cypher_primitive(graph_pool, "acme", "weekly_issue_trends", {"limit": 10})
            self.assertGreaterEqual(len(trends), 1)
            self.assertEqual(len(PRIMITIVES), 10)
        finally:
            graph_pool.close_all()

    def test_readonly_cypher_blocks_mutations_and_tenant_isolation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            graph_pool = self._new_pool(in_memory=False, base_dir=tmpdir)
            try:
                subs = _sample_subgraphs("tenant_a")
                graph_pool.ingest_subgraph_and_crosslink("tenant_a", subs[0])

                rows = graph_pool.readonly_cypher(
                    "tenant_a", "MATCH (i:Issue) RETURN i.slug AS slug"
                )
                self.assertEqual(rows, [{"slug": "gst-invoice-pdf-500"}])

                # Tenant B cannot see Tenant A's data (physically separate `.rl` file)
                rows_b = graph_pool.readonly_cypher(
                    "tenant_b", "MATCH (i:Issue) RETURN i.slug AS slug"
                )
                self.assertEqual(rows_b, [])

                for forbidden in (
                    "CREATE (x:Issue {slug:'hack'}) RETURN x",
                    "MATCH (n) DELETE n",
                    "MATCH (n:Issue) SET n.title = 'oops' RETURN n",
                    "DROP INDEX issue_emb",
                ):
                    with self.assertRaises(ValueError):
                        graph_pool.readonly_cypher("tenant_a", forbidden)

                # Concurrent ingestion against tenant_a serializes cleanly without lock errors
                with ThreadPoolExecutor(max_workers=3) as ex:
                    futs = [
                        ex.submit(graph_pool.ingest_subgraph_and_crosslink, "tenant_a", sub)
                        for sub in subs[1:]
                    ]
                    for f in futs:
                        self.assertGreater(f.result()["nodes_written"], 0)

                # GraphRAG search + neighborhood expansion works
                gr = graph_pool.graphrag_search_and_expand("tenant_a", query="GST invoice PDF failure")
                self.assertGreaterEqual(len(gr["matches"]), 1)
                self.assertEqual(gr["matches"][0]["seed"]["slug"], "gst-invoice-pdf-500")
            finally:
                graph_pool.close_all()

    def test_rebuild_from_postgres_subgraphs_and_extractor(self):
        graph_pool = self._new_pool(in_memory=True)
        fake_pool = _make_fake_pool("acme")
        try:
            subs = _sample_subgraphs("acme")
            # Strip raw vectors just like Postgres storage does, verify rebuild re-embeds and restores graph
            stripped = []
            for s in subs:
                s_copy = json.loads(json.dumps(s))
                for n in s_copy["nodes"]:
                    n["properties"].pop("embedding", None)
                stripped.append(s_copy)

            stats = graph_pool.rebuild_company_graph("acme", stripped)
            self.assertEqual(stats["rebuilt_requests"], 3)
            self.assertGreater(graph_pool.summary("acme")["edges_by_type"].get("RELATED_TO", 0), 0)

            # End-to-end project_request_to_graph with mocked LLM
            mock_llm = MagicMock()
            mock_llm.chat.completions.create.return_value = SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "summary": "Customer hit CSV export timeout",
                                    "issues": [
                                        {
                                            "slug": "csv-export-timeout",
                                            "title": "CSV Export Timeout",
                                            "category": "bug",
                                            "issue_type": "product_defect",
                                            "owner_team": "reporting",
                                            "description": "Large CSV export times out",
                                            "status": "open",
                                        }
                                    ],
                                    "features": [
                                        {
                                            "slug": "csv-export",
                                            "name": "CSV Export",
                                            "area": "analytics",
                                            "flow_stage": "reporting",
                                        }
                                    ],
                                    "gaps": [],
                                    "resolution": {
                                        "slug": "escalated-csv-timeout",
                                        "summary": "Escalated to reporting team",
                                        "actor_type": "human_escalation",
                                        "outcome": "escalated",
                                    },
                                    "feedback": [],
                                    "issue_affects_feature": [
                                        {
                                            "issue_slug": "csv-export-timeout",
                                            "feature_slug": "csv-export",
                                        }
                                    ],
                                }
                            )
                        )
                    )
                ]
            )
            proj = project_request_to_graph(
                fake_pool,
                graph_pool,
                request_id="req-99",
                company_id="acme",
                conversation_id="conv-99",
                user_id="user-charlie",
                state={
                    "status": "escalated",
                    "intent": "export_bug",
                    "severity": 4,
                    "escalation": True,
                    "customer_input": {"text": "CSV export times out for charlie@acme.test"},
                    "messages": [{"role": "user", "content": "CSV export times out"}],
                },
                llm_client=mock_llm,
            )
            self.assertEqual(proj["status"], "completed")
            rows = graph_pool.readonly_cypher(
                "acme", "MATCH (i:Issue {slug:'csv-export-timeout'}) RETURN i.title AS title"
            )
            self.assertEqual(rows, [{"title": "CSV Export Timeout"}])
        finally:
            graph_pool.close_all()

    def test_intelligence_chat_error_recovery_and_kb_draft(self):
        graph_pool = self._new_pool(in_memory=True)
        fake_pool = _make_fake_pool("acme")
        try:
            for sub in _sample_subgraphs("acme"):
                graph_pool.ingest_subgraph_and_crosslink("acme", sub)

            # Simulate 3-turn chat: 1) invalid custom cypher -> error recovery with tools still attached
            # 2) deterministic primitive top_issues_breakdown -> cites req-1
            # 3) final grounded markdown response
            turn_responses = [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content="",
                                tool_calls=[
                                    SimpleNamespace(
                                        id="tc-1",
                                        function=SimpleNamespace(
                                            name="run_custom_read_only_cypher",
                                            arguments=json.dumps({"query": "DELETE (n)"}),
                                        ),
                                    )
                                ],
                            )
                        )
                    ]
                ),
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content="",
                                tool_calls=[
                                    SimpleNamespace(
                                        id="tc-2",
                                        function=SimpleNamespace(
                                            name="run_cypher_primitive",
                                            arguments=json.dumps(
                                                {
                                                    "primitive_name": "issue_deep_dive",
                                                    "params": {"issue_slug": "gst-invoice-pdf-500"},
                                                }
                                            ),
                                        ),
                                    )
                                ],
                            )
                        )
                    ]
                ),
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content="Top escalated issue is **GST Invoice PDF 500 Error** (`req-1`).",
                                tool_calls=[],
                            )
                        )
                    ]
                ),
            ]
            mock_llm = MagicMock()
            mock_llm.chat.completions.create.side_effect = turn_responses

            ans = answer_intelligence_query(
                fake_pool,
                graph_pool,
                "acme",
                query="Which issues were escalated and why?",
                llm_client=mock_llm,
            )
            self.assertIn("GST Invoice PDF 500 Error", ans["answer"])
            self.assertEqual(len(ans["tool_trace"]), 2)
            self.assertIsNotNone(ans["tool_trace"][0]["error"])
            self.assertIsNone(ans["tool_trace"][1]["error"])
            self.assertEqual(mock_llm.chat.completions.create.call_count, 3)
            # Tools remain passed during recovery turn
            self.assertIn("tools", mock_llm.chat.completions.create.call_args_list[1].kwargs)
            cited_ids = {c["request_id"] for c in ans["cited_requests"]}
            self.assertIn("req-1", cited_ids)

            # KB Draft fallback when LLM fails still produces structured markdown
            failing_llm = MagicMock()
            failing_llm.chat.completions.create.side_effect = RuntimeError("offline")
            draft = generate_kb_draft(
                fake_pool,
                graph_pool,
                "acme",
                issue_slug="gst-invoice-pdf-500",
                gap_slug="gst-pdf-error-codes",
                llm_client=failing_llm,
            )
            self.assertEqual(draft["evidence_count"], 1)
            self.assertIn("gst-invoice-pdf-500", draft["markdown"])
        finally:
            graph_pool.close_all()

    def test_intelligence_routes_rbac_wiring_and_execution(self):
        expected_paths = {
            "/api/admin/companies/{company_id}/intelligence/overview",
            "/api/admin/companies/{company_id}/intelligence/subgraph",
            "/api/admin/companies/{company_id}/intelligence/chat",
            "/api/admin/companies/{company_id}/intelligence/kb-draft",
            "/api/admin/companies/{company_id}/intelligence/sync",
        }
        found = {}
        for route in admin_router.routes:
            if route.path in expected_paths:
                deps = {d.call for d in route.dependant.dependencies}
                found[route.path] = deps
        self.assertEqual(set(found.keys()), expected_paths)
        for path, deps in found.items():
            self.assertIn(require_company_admin, deps, f"{path} must require_company_admin")

        # Execute overview & subgraph route functions with mocked request.app.state
        graph_pool = self._new_pool(in_memory=True)
        fake_pool = _make_fake_pool("acme")
        try:
            for sub in _sample_subgraphs("acme"):
                graph_pool.ingest_subgraph_and_crosslink("acme", sub)
            req = SimpleNamespace(
                app=SimpleNamespace(
                    state=SimpleNamespace(db_pool=fake_pool, graph_pool=graph_pool)
                )
            )
            ov = get_company_intelligence_overview("acme", req, access={"company_id": "acme"})
            self.assertEqual(ov["company_id"], "acme")
            self.assertEqual(len(ov["top_issues"]), 3)

            sub_resp = get_company_intelligence_subgraph(
                "acme", req, issue_slug="gst-invoice-pdf-500", customer_id=None, limit=25, access={"company_id": "acme"}
            )
            self.assertGreater(len(sub_resp["nodes"]), 1)

            with patch.dict("os.environ", {"SUPPORT_INTELLIGENCE_ENABLED": "false"}):
                with self.assertRaises(HTTPException) as ctx:
                    get_company_intelligence_overview("acme", req, access={"company_id": "acme"})
                self.assertEqual(ctx.exception.status_code, 503)

            # Verify sync wraps unexpected errors cleanly into HTTPException(500) so CORS headers are preserved
            broken_req = SimpleNamespace(
                app=SimpleNamespace(
                    state=SimpleNamespace(db_pool=fake_pool, graph_pool=graph_pool)
                )
            )
            with patch(
                "customer_support.api.routes.admin.rebuild_or_sync_company_intelligence",
                side_effect=RuntimeError("boom"),
            ):
                with self.assertRaises(HTTPException) as sync_ctx:
                    post_company_intelligence_sync(
                        "acme",
                        broken_req,
                        IntelligenceSyncRequest(limit=10, rebuild=False),
                        access={"company_id": "acme"},
                    )
                self.assertEqual(sync_ctx.exception.status_code, 500)
                self.assertIn("boom", sync_ctx.exception.detail)

            # Verify startup auto-backfill honors SUPPORT_INTELLIGENCE_AUTO_BACKFILL=false and runs asynchronously when enabled
            with patch.dict("os.environ", {"SUPPORT_INTELLIGENCE_AUTO_BACKFILL": "false"}):
                self.assertIsNone(schedule_startup_backfill(fake_pool, graph_pool))
            with patch(
                "customer_support.api.services.intelligence_extractor.list_unprojected_requests",
                return_value=[{"request_id": "req-x"}],
            ), patch(
                "customer_support.api.services.intelligence_extractor.backfill_company_requests",
                return_value={"processed": 1, "succeeded": 1, "failed": 0},
            ) as mock_backfill:
                fut = schedule_startup_backfill(fake_pool, graph_pool)
                self.assertIsNotNone(fut)
                res = fut.result(timeout=5)
                self.assertIn("acme", res)
                self.assertEqual(res["acme"]["succeeded"], 1)
                mock_backfill.assert_called_once()
        finally:
            graph_pool.close_all()


if __name__ == "__main__":
    unittest.main()
