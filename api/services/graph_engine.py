"""
Per-company RelateDB graph engine with single-owner actor threads and Azure OpenAI embeddings.

Design constraints respected:
  - Embedded RelateDB `.rl` connections are thread-affine and single-process locked.
  - Each `company_id` maps to its own isolated `<graph_dir>/<company_id>.rl` file.
  - Each open `.rl` file is owned exclusively by one worker thread driven via `Queue` + `Future`.
  - Embeddings use Relay's configured `EMBEDDING_DEPLOYMENT` (`VECTOR_DIMENSIONS = 3072`).
"""
from __future__ import annotations

import logging
import math
import os
import re
import time
from concurrent.futures import Future
from pathlib import Path
from queue import Queue
from threading import Lock, Thread
from typing import Any, Callable

import relate

from customer_support.retrieval.search import VECTOR_DIMENSIONS, create_embedding_client

logger = logging.getLogger(__name__)

_SAFE_COMPANY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FORBIDDEN_WRITE_CYPHER_RE = re.compile(
    r"\b(CREATE|MERGE|SET|DELETE|DETACH|DROP|REMOVE|LOAD\s+CSV|ALTER|GRANT|REVOKE)\b",
    flags=re.IGNORECASE,
)

ALLOWED_LABELS = {
    "Company",
    "Customer",
    "Request",
    "Issue",
    "Feature",
    "KnowledgeGap",
    "UserInfoGap",
    "KnowledgeChunk",
    "Resolution",
    "Feedback",
}

ALLOWED_RELS = {
    "HAS_CUSTOMER",
    "SUBMITTED",
    "REPORTS",
    "AFFECTS",
    "TOUCHES_FEATURE",
    "RETRIEVED",
    "ENCOUNTERED_GAP",
    "LACKED_USER_INFO",
    "HANDLED_WITH",
    "EXPRESSED",
}

GRAPHRAG_INDEX_CFG = {
    "Issue": (
        "issue_emb",
        "issue_ft",
        "slug",
        ["slug", "title", "category", "issue_type", "owner_team", "description"],
    ),
    "Feature": (
        "feature_emb",
        "feature_ft",
        "slug",
        ["slug", "name", "area", "flow_stage", "owner_team", "description"],
    ),
    "KnowledgeGap": (
        "gap_emb",
        "gap_ft",
        "slug",
        ["slug", "description", "gap_type"],
    ),
    "UserInfoGap": (
        "user_gap_emb",
        "user_gap_ft",
        "slug",
        ["slug", "description", "gap_category", "reply_pattern"],
    ),
    "Resolution": (
        "res_emb",
        "res_ft",
        "slug",
        ["slug", "summary", "actor_type"],
    ),
    "Feedback": (
        "fb_emb",
        "fb_ft",
        "slug",
        ["slug", "kind", "summary"],
    ),
    "Request": (
        "req_emb",
        "req_ft",
        "request_id",
        ["request_id", "intent", "status", "query_text", "summary"],
    ),
}


def _normalize_vector(vec: list[float], expected_dim: int = VECTOR_DIMENSIONS) -> list[float]:
    if len(vec) != expected_dim:
        raise ValueError(f"Expected {expected_dim} embedding dimensions, got {len(vec)}")
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 0.0:
        return [float(x) for x in vec]
    return [float(x) / norm for x in vec]


class AzureEmbeddingService:
    """Batch embedding client backed by Relay's configured `EMBEDDING_DEPLOYMENT`."""

    def __init__(
        self,
        *,
        vector_dim: int = VECTOR_DIMENSIONS,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
    ):
        self.vector_dim = vector_dim
        self._embed_fn = embed_fn
        self._client = None

    def _get_client(self):
        if self._client is None:
            self._client = create_embedding_client()
        return self._client

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        cleaned = [(t or "").strip()[:8000] or "empty" for t in texts]
        if self._embed_fn is not None:
            raw = self._embed_fn(cleaned)
            return [_normalize_vector(v, self.vector_dim) for v in raw]

        model = os.getenv("EMBEDDING_DEPLOYMENT")
        if not model:
            raise RuntimeError("EMBEDDING_DEPLOYMENT environment variable is required.")
        client = self._get_client()

        out: list[list[float]] = []
        batch_size = 16
        for start in range(0, len(cleaned), batch_size):
            batch = cleaned[start : start + batch_size]
            response = client.embed(input=batch, model=model)
            sorted_items = sorted(response.data, key=lambda item: item.index)
            for item in sorted_items:
                out.append(_normalize_vector(list(item.embedding), self.vector_dim))
        return out

    def embed_one(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]


class CompanyRelateActor:
    """Owns one thread-affine RelateDB connection serialized via Queue + Future."""

    def __init__(
        self,
        db_path: str | Path,
        embedding_service: AzureEmbeddingService,
    ):
        self.db_path = str(db_path)
        self.embedding_service = embedding_service
        self.last_used_at = time.monotonic()
        self._queue: Queue = Queue()
        self._worker = Thread(target=self._run_loop, daemon=True)
        self._worker.start()
        self.submit("ensure_schema", {})

    @property
    def vector_dim(self) -> int:
        return self.embedding_service.vector_dim

    def _run_loop(self) -> None:
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = relate.connect(self.db_path)
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    self._queue.task_done()
                    break
                op, payload, future = item
                try:
                    result = self._handle(conn, op, payload)
                    future.set_result(result)
                except Exception as exc:
                    future.set_exception(exc)
                finally:
                    self._queue.task_done()
        finally:
            conn.close()

    def submit(self, op: str, payload: dict[str, Any]) -> Any:
        self.last_used_at = time.monotonic()
        fut: Future = Future()
        self._queue.put((op, payload, fut))
        return fut.result()

    def close(self) -> None:
        self._queue.join()
        self._queue.put(None)
        self._worker.join(timeout=10)

    def _handle(self, conn: Any, op: str, payload: dict[str, Any]) -> Any:
        if op == "ensure_schema":
            return self._ensure_schema(conn)
        if op == "hybrid_search":
            return self._hybrid_search_label(
                conn,
                label=payload["label"],
                vec_index=payload["vec_index"],
                ft_index=payload["ft_index"],
                key_prop=payload["key_prop"],
                return_props=payload["return_props"],
                query_text=payload["query"],
                limit=int(payload.get("limit") or 5),
            )
        if op == "hybrid_candidates":
            return self._hybrid_candidates(conn, payload)
        if op == "graphrag_expand":
            return self._graphrag_expand(conn, payload)
        if op == "ingest_subgraph":
            return self._ingest_subgraph_and_crosslink(conn, payload)
        if op == "readonly_cypher":
            return self._readonly_cypher(conn, payload)
        if op == "visual_subgraph":
            return self._get_visual_subgraph(conn, payload)
        if op == "summary":
            return self._summary(conn)
        raise ValueError(f"Unknown RelateDB operation: {op}")

    def _ensure_schema(self, conn: Any) -> dict[str, Any]:
        ddl = [
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Company) REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Customer) REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Request) REQUIRE n.request_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Issue) REQUIRE n.slug IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Feature) REQUIRE n.slug IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:KnowledgeGap) REQUIRE n.slug IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:UserInfoGap) REQUIRE n.slug IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:KnowledgeChunk) REQUIRE n.chunk_id IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Resolution) REQUIRE n.slug IS UNIQUE",
            "CREATE CONSTRAINT IF NOT EXISTS FOR (n:Feedback) REQUIRE n.slug IS UNIQUE",
            # Vector indexes
            "CREATE VECTOR INDEX IF NOT EXISTS req_emb FOR (n:Request) ON (n.embedding)",
            "CREATE VECTOR INDEX IF NOT EXISTS issue_emb FOR (n:Issue) ON (n.embedding)",
            "CREATE VECTOR INDEX IF NOT EXISTS feature_emb FOR (n:Feature) ON (n.embedding)",
            "CREATE VECTOR INDEX IF NOT EXISTS gap_emb FOR (n:KnowledgeGap) ON (n.embedding)",
            "CREATE VECTOR INDEX IF NOT EXISTS user_gap_emb FOR (n:UserInfoGap) ON (n.embedding)",
            "CREATE VECTOR INDEX IF NOT EXISTS res_emb FOR (n:Resolution) ON (n.embedding)",
            "CREATE VECTOR INDEX IF NOT EXISTS fb_emb FOR (n:Feedback) ON (n.embedding)",
            # Full-text indexes
            "CREATE FULLTEXT INDEX IF NOT EXISTS req_ft FOR (n:Request) ON EACH [n.query_text, n.summary]",
            "CREATE FULLTEXT INDEX IF NOT EXISTS issue_ft FOR (n:Issue) ON EACH [n.title, n.description, n.category]",
            "CREATE FULLTEXT INDEX IF NOT EXISTS feature_ft FOR (n:Feature) ON EACH [n.name, n.area, n.description]",
            "CREATE FULLTEXT INDEX IF NOT EXISTS gap_ft FOR (n:KnowledgeGap) ON EACH [n.description, n.gap_type]",
            "CREATE FULLTEXT INDEX IF NOT EXISTS user_gap_ft FOR (n:UserInfoGap) ON EACH [n.description, n.gap_category, n.reply_pattern]",
            "CREATE FULLTEXT INDEX IF NOT EXISTS res_ft FOR (n:Resolution) ON EACH [n.summary, n.actor_type]",
            "CREATE FULLTEXT INDEX IF NOT EXISTS fb_ft FOR (n:Feedback) ON EACH [n.summary, n.kind]",
        ]
        for stmt in ddl:
            conn.execute(stmt)
        return {"status": "ok", "statements": len(ddl)}

    def _hybrid_search_label(
        self,
        conn: Any,
        *,
        label: str,
        vec_index: str,
        ft_index: str,
        key_prop: str,
        return_props: list[str],
        query_text: str,
        query_embedding: list[float] | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        clean = (query_text or "").strip()
        if not clean:
            return []

        cnt_row = conn.execute(f"MATCH (n:{label}) RETURN count(n) AS c").single()
        if not cnt_row or int(cnt_row["c"]) == 0:
            return []

        ret_clause = ", ".join(f"n.{p} AS {p}" for p in return_props)
        q_emb = query_embedding if query_embedding is not None else self.embedding_service.embed_one(clean)

        vec_rows = []
        try:
            vec_rows = conn.execute(
                f"""
                MATCH (n:{label})
                SEARCH n IN (
                    VECTOR INDEX {vec_index}
                    FOR $q_emb
                    LIMIT $limit
                ) SCORE AS similarity
                RETURN {ret_clause}, similarity
                ORDER BY similarity DESC
                """,
                {"q_emb": q_emb, "limit": limit},
            ).fetchall()
        except Exception as exc:
            logger.debug("Vector search skipped for %s: %s", label, exc)

        ft_rows = []
        ft_query = " ".join(re.findall(r"[A-Za-z0-9]+", clean)[:18])
        if ft_query:
            try:
                ft_rows = conn.execute(
                    f"""
                    MATCH (n:{label})
                    SEARCH n IN (
                        FULLTEXT INDEX {ft_index}
                        FOR $q_text
                        LIMIT $limit
                    ) SCORE AS relevance
                    RETURN {ret_clause}, relevance
                    ORDER BY relevance DESC
                    """,
                    {"q_text": ft_query, "limit": limit},
                ).fetchall()
            except Exception as exc:
                logger.debug("Fulltext search skipped for %s: %s", label, exc)

        k = 60
        scores: dict[str, float] = {}
        items: dict[str, dict[str, Any]] = {}

        for rank, row in enumerate(ft_rows, start=1):
            d = dict(row)
            key = str(d.get(key_prop) or "")
            if not key:
                continue
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            d["ft_score"] = d.pop("relevance", None)
            items.setdefault(key, {}).update(d)

        for rank, row in enumerate(vec_rows, start=1):
            d = dict(row)
            key = str(d.get(key_prop) or "")
            if not key:
                continue
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            d["vec_score"] = d.pop("similarity", None)
            items.setdefault(key, {}).update(d)

        ranked = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)[:limit]
        return [{**items[key], "rrf_score": round(score, 6)} for key, score in ranked]

    def _hybrid_candidates(self, conn: Any, payload: dict[str, Any]) -> dict[str, Any]:
        issue_query = str(payload.get("issue_query") or "").strip()
        gap_query = str(payload.get("gap_query") or issue_query).strip()
        limit = int(payload.get("limit") or 8)

        # Skip embedding API calls completely if no candidate nodes exist yet
        has_any = False
        for lbl in ("Issue", "Feature", "KnowledgeGap", "UserInfoGap", "Resolution", "Feedback"):
            row = conn.execute(f"MATCH (n:{lbl}) RETURN count(n) AS c").single()
            if row and int(row["c"]) > 0:
                has_any = True
                break
        if not has_any:
            return {
                "issues": [],
                "features": [],
                "gaps": [],
                "user_info_gaps": [],
                "resolutions": [],
                "feedback": [],
            }

        issue_vec: list[float] | None = None
        gap_vec: list[float] | None = None
        to_embed: list[str] = []
        if issue_query:
            to_embed.append(issue_query)
        if gap_query and gap_query != issue_query:
            to_embed.append(gap_query)
        if to_embed:
            vecs = self.embedding_service.embed_texts(to_embed)
            idx = 0
            if issue_query:
                issue_vec = vecs[idx]
                idx += 1
            if gap_query == issue_query:
                gap_vec = issue_vec
            elif gap_query:
                gap_vec = vecs[idx]

        return {
            "issues": self._hybrid_search_label(
                conn,
                label="Issue",
                vec_index="issue_emb",
                ft_index="issue_ft",
                key_prop="slug",
                return_props=["slug", "title", "category", "description"],
                query_text=issue_query,
                query_embedding=issue_vec,
                limit=limit,
            ),
            "features": self._hybrid_search_label(
                conn,
                label="Feature",
                vec_index="feature_emb",
                ft_index="feature_ft",
                key_prop="slug",
                return_props=["slug", "name", "area", "description"],
                query_text=issue_query,
                query_embedding=issue_vec,
                limit=limit,
            ),
            "gaps": self._hybrid_search_label(
                conn,
                label="KnowledgeGap",
                vec_index="gap_emb",
                ft_index="gap_ft",
                key_prop="slug",
                return_props=["slug", "description", "gap_type"],
                query_text=gap_query,
                query_embedding=gap_vec,
                limit=limit,
            ),
            "user_info_gaps": self._hybrid_search_label(
                conn,
                label="UserInfoGap",
                vec_index="user_gap_emb",
                ft_index="user_gap_ft",
                key_prop="slug",
                return_props=["slug", "description", "gap_category", "reply_pattern"],
                query_text=gap_query,
                query_embedding=gap_vec,
                limit=limit,
            ),
            "resolutions": self._hybrid_search_label(
                conn,
                label="Resolution",
                vec_index="res_emb",
                ft_index="res_ft",
                key_prop="slug",
                return_props=["slug", "summary", "actor_type"],
                query_text=issue_query,
                query_embedding=issue_vec,
                limit=limit,
            ),
            "feedback": self._hybrid_search_label(
                conn,
                label="Feedback",
                vec_index="fb_emb",
                ft_index="fb_ft",
                key_prop="slug",
                return_props=["slug", "kind", "summary"],
                query_text=issue_query,
                query_embedding=issue_vec,
                limit=limit,
            ),
        }

    def _graphrag_expand(self, conn: Any, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query") or "").strip()
        label = str(payload.get("label") or "Issue")
        limit = int(payload.get("limit") or 5)
        if label not in GRAPHRAG_INDEX_CFG:
            raise ValueError(f"Unsupported GraphRAG label: {label}")

        vec_idx, ft_idx, key_prop, ret_props = GRAPHRAG_INDEX_CFG[label]
        seeds = self._hybrid_search_label(
            conn,
            label=label,
            vec_index=vec_idx,
            ft_index=ft_idx,
            key_prop=key_prop,
            return_props=ret_props,
            query_text=query,
            limit=limit,
        )

        expanded = []
        for seed in seeds:
            key_val = seed.get(key_prop)
            if not key_val:
                continue
            if label == "Issue":
                nbrs = [
                    dict(r)
                    for r in conn.execute(
                        """
                        MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[:REPORTS]->(i:Issue {slug: $k})
                        OPTIONAL MATCH (r)-[:TOUCHES_FEATURE]->(f:Feature)
                        OPTIONAL MATCH (r)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
                        OPTIONAL MATCH (r)-[:RETRIEVED]->(kc:KnowledgeChunk)
                        OPTIONAL MATCH (r)-[h:HANDLED_WITH]->(res:Resolution)
                        OPTIONAL MATCH (r)-[:EXPRESSED]->(fb:Feedback)
                        OPTIONAL MATCH (i)-[rel:RELATED_TO]-(other:Issue)
                        RETURN collect(DISTINCT r.request_id) AS request_ids,
                               collect(DISTINCT cu.id) AS customers,
                               count(DISTINCT r.request_id) AS request_count,
                               count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                               collect(DISTINCT f.slug) AS features,
                               collect(DISTINCT kg.slug) AS knowledge_gaps,
                               collect(DISTINCT {chunk_id: kc.chunk_id, doc: kc.document_title, section: kc.section})[0..5] AS kb_chunks,
                               collect(DISTINCT {actor: h.actor_type, outcome: h.outcome, summary: res.summary})[0..4] AS resolutions,
                               collect(DISTINCT fb.summary)[0..4] AS feedback_samples,
                               collect(DISTINCT {related_slug: other.slug, similarity: rel.similarity})[0..4] AS related_issues
                        """,
                        {"k": key_val},
                    ).fetchall()
                ]
                expanded.append({"seed": seed, "neighborhood": nbrs[0] if nbrs else {}})
            elif label == "Feature":
                nbrs = [
                    dict(r)
                    for r in conn.execute(
                        """
                        MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[:TOUCHES_FEATURE]->(f:Feature {slug: $k})
                        OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
                        OPTIONAL MATCH (r)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
                        OPTIONAL MATCH (r)-[:EXPRESSED]->(fb:Feedback)
                        RETURN collect(DISTINCT r.request_id) AS request_ids,
                               collect(DISTINCT cu.id) AS customers,
                               count(DISTINCT r.request_id) AS request_count,
                               count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                               collect(DISTINCT i.slug) AS issues,
                               collect(DISTINCT kg.slug) AS knowledge_gaps,
                               collect(DISTINCT fb.summary)[0..5] AS feedback_samples
                        """,
                        {"k": key_val},
                    ).fetchall()
                ]
                expanded.append({"seed": seed, "neighborhood": nbrs[0] if nbrs else {}})
            elif label == "KnowledgeGap":
                nbrs = [
                    dict(r)
                    for r in conn.execute(
                        """
                        MATCH (r:Request)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap {slug: $k})
                        OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
                        OPTIONAL MATCH (r)-[:RETRIEVED]->(kc:KnowledgeChunk)
                        RETURN collect(DISTINCT r.request_id) AS request_ids,
                               count(DISTINCT r.request_id) AS request_count,
                               count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                               collect(DISTINCT i.slug) AS issues,
                               collect(DISTINCT {chunk_id: kc.chunk_id, doc: kc.document_title, section: kc.section})[0..5] AS kb_chunks
                        """,
                        {"k": key_val},
                    ).fetchall()
                ]
                expanded.append({"seed": seed, "neighborhood": nbrs[0] if nbrs else {}})
            elif label == "UserInfoGap":
                nbrs = [
                    dict(r)
                    for r in conn.execute(
                        """
                        MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[lu:LACKED_USER_INFO]->(ug:UserInfoGap {slug: $k})
                        OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
                        RETURN collect(DISTINCT r.request_id) AS request_ids,
                               collect(DISTINCT cu.id) AS customers,
                               count(DISTINCT r.request_id) AS request_count,
                               count(DISTINCT CASE WHEN r.escalation = true THEN r.request_id END) AS escalated_count,
                               collect(DISTINCT lu.reply_quality)[0..5] AS reply_qualities,
                               collect(DISTINCT i.slug) AS issues
                        """,
                        {"k": key_val},
                    ).fetchall()
                ]
                expanded.append({"seed": seed, "neighborhood": nbrs[0] if nbrs else {}})
            elif label == "Request":
                nbrs = [
                    dict(r)
                    for r in conn.execute(
                        """
                        MATCH (cu:Customer)-[:SUBMITTED]->(r:Request {request_id: $k})
                        OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
                        OPTIONAL MATCH (r)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
                        OPTIONAL MATCH (r)-[h:HANDLED_WITH]->(res:Resolution)
                        OPTIONAL MATCH (r)-[sr:SIMILAR_REQUEST]-(other:Request)
                        OPTIONAL MATCH (r)-[fh:FOLLOWS_CUSTOMER_HISTORY]-(prior:Request)
                        RETURN cu.id AS customer_id,
                               collect(DISTINCT i.slug) AS issues,
                               collect(DISTINCT kg.slug) AS knowledge_gaps,
                               collect(DISTINCT {actor: h.actor_type, outcome: h.outcome, summary: res.summary})[0..2] AS resolution,
                               collect(DISTINCT {req: other.request_id, sim: sr.similarity})[0..4] AS similar_requests,
                               collect(DISTINCT {req: prior.request_id, sim: fh.similarity})[0..4] AS customer_history_links
                        """,
                        {"k": key_val},
                    ).fetchall()
                ]
                expanded.append({"seed": seed, "neighborhood": nbrs[0] if nbrs else {}})
            else:
                expanded.append({"seed": seed, "neighborhood": {}})

        return {"query": query, "label": label, "matches": expanded}

    def _ingest_subgraph_and_crosslink(self, conn: Any, payload: dict[str, Any]) -> dict[str, Any]:
        subgraph = payload["subgraph"]
        issue_threshold = float(
            payload.get("issue_rag_threshold")
            or os.getenv("INTELLIGENCE_ISSUE_RAG_THRESHOLD", "0.72")
        )
        request_threshold = float(
            payload.get("request_rag_threshold")
            or os.getenv("INTELLIGENCE_REQUEST_RAG_THRESHOLD", "0.78")
        )
        same_cust_threshold = float(
            payload.get("same_customer_threshold")
            or os.getenv("INTELLIGENCE_SAME_CUSTOMER_THRESHOLD", "0.70")
        )

        cid = str(subgraph["company_id"])
        req_id = str(subgraph["request_id"])
        conv_id = str(subgraph["conversation_id"])
        nodes = list(subgraph.get("nodes") or [])
        edges = list(subgraph.get("edges") or [])

        # Batch-embed any node with embed_text lacking an embedding vector
        embed_indices: list[int] = []
        embed_texts: list[str] = []
        for idx, node in enumerate(nodes):
            props = node.get("properties") or {}
            if node.get("embed_text") and not props.get("embedding"):
                embed_indices.append(idx)
                embed_texts.append(str(node["embed_text"]))

        node_embeddings: dict[int, list[float]] = {}
        if embed_texts:
            vectors = self.embedding_service.embed_texts(embed_texts)
            for idx, vec in zip(embed_indices, vectors):
                node_embeddings[idx] = vec

        id_map: dict[str, tuple[str, str, str]] = {}
        ingested_issues: list[dict[str, Any]] = []
        req_embedding: list[float] | None = None
        cust_id: str | None = None

        for idx, node in enumerate(nodes):
            lbl = str(node.get("label") or "")
            key_prop = str(node.get("key") or "")
            props = dict(node.get("properties") or {})
            if lbl not in ALLOWED_LABELS or not _SAFE_IDENT_RE.match(key_prop):
                continue
            key_val = str(props.get(key_prop) or "").strip()
            if not key_val:
                continue

            nid = str(node.get("id") or f"{lbl}:{key_val}")
            id_map[nid] = (lbl, key_prop, key_val)
            if lbl == "Customer":
                cust_id = key_val

            emb = node_embeddings.get(idx) or props.pop("embedding", None)
            if isinstance(emb, list) and len(emb) == self.vector_dim:
                emb = _normalize_vector(emb, self.vector_dim)
            else:
                emb = None

            if lbl == "Request" and emb is not None:
                req_embedding = emb
            if lbl == "Issue" and emb is not None:
                ingested_issues.append({"slug": key_val, "embedding": emb})

            on_create_clauses = []
            set_clauses = []
            params: dict[str, Any] = {"key_val": key_val}
            p_idx = 0
            for pk, pv in props.items():
                if pk == key_prop or pk == "embedding" or not _SAFE_IDENT_RE.match(pk):
                    continue
                pname = f"p_{p_idx}"
                p_idx += 1
                params[pname] = pv
                if pk == "first_seen_at":
                    on_create_clauses.append(f"n.{pk} = ${pname}")
                else:
                    set_clauses.append(f"n.{pk} = ${pname}")

            if emb is not None:
                params["emb"] = emb
                set_clauses.append(f"n.embedding = vector($emb, {self.vector_dim}, FLOAT32)")

            on_create_sql = ("ON CREATE SET " + ", ".join(on_create_clauses)) if on_create_clauses else ""
            set_sql = ("SET " + ", ".join(set_clauses)) if set_clauses else ""
            conn.execute(
                f"MERGE (n:{lbl} {{{key_prop}: $key_val}}) {on_create_sql} {set_sql}",
                params,
            )

        edges_written = 0
        for edge in edges:
            rtype = str(edge.get("type") or "")
            if rtype not in ALLOWED_RELS:
                continue
            src = id_map.get(str(edge.get("from") or ""))
            dst = id_map.get(str(edge.get("to") or ""))
            if not src or not dst:
                continue
            s_lbl, s_key, s_val = src
            d_lbl, d_key, d_val = dst
            e_props = dict(edge.get("properties") or {})
            e_props.setdefault("company_id", cid)
            e_props.setdefault("request_id", req_id)

            set_clauses = []
            params = {"s_val": s_val, "d_val": d_val}
            p_idx = 0
            for pk, pv in e_props.items():
                if not _SAFE_IDENT_RE.match(pk):
                    continue
                pname = f"ep_{p_idx}"
                p_idx += 1
                params[pname] = pv
                set_clauses.append(f"rel.{pk} = ${pname}")
            set_sql = ("SET " + ", ".join(set_clauses)) if set_clauses else ""

            conn.execute(
                f"""
                MATCH (a:{s_lbl} {{{s_key}: $s_val}}), (b:{d_lbl} {{{d_key}: $d_val}})
                MERGE (a)-[rel:{rtype}]->(b)
                {set_sql}
                """,
                params,
            )
            edges_written += 1

        # RAG Issue <-> Issue cross-linking
        rag_issue_links = []
        for iss in ingested_issues:
            slug = iss["slug"]
            emb = iss["embedding"]
            hits = conn.execute(
                """
                MATCH (other:Issue)
                SEARCH other IN (
                    VECTOR INDEX issue_emb
                    FOR $emb
                    LIMIT 6
                ) SCORE AS sim
                WHERE other.slug <> $slug AND sim >= $thr
                RETURN other.slug AS other_slug, sim
                ORDER BY sim DESC
                """,
                {"emb": emb, "slug": slug, "thr": issue_threshold},
            ).fetchall()
            for h in hits:
                other_slug = str(h["other_slug"])
                sim = float(h["sim"])
                a_slug, b_slug = (slug, other_slug) if slug < other_slug else (other_slug, slug)
                status = "confirmed" if sim >= 0.78 else "provisional"
                conn.execute(
                    """
                    MATCH (a:Issue {slug: $a_slug}), (b:Issue {slug: $b_slug})
                    MERGE (a)-[rel:RELATED_TO]->(b)
                    SET rel.similarity = $sim,
                        rel.relation_type = 'semantic_rag_match',
                        rel.method = 'rag_vector_threshold',
                        rel.status = $status,
                        rel.company_id = $cid
                    """,
                    {
                        "a_slug": a_slug,
                        "b_slug": b_slug,
                        "sim": round(sim, 4),
                        "status": status,
                        "cid": cid,
                    },
                )
                rag_issue_links.append(
                    {"a": a_slug, "b": b_slug, "similarity": round(sim, 4), "status": status}
                )

        # RAG Request <-> Request cross-linking
        rag_request_links = []
        if req_embedding is not None and cust_id is not None:
            hits = conn.execute(
                """
                MATCH (other:Request)<-[:SUBMITTED]-(ocu:Customer)
                SEARCH other IN (
                    VECTOR INDEX req_emb
                    FOR $emb
                    LIMIT 8
                ) SCORE AS sim
                WHERE other.request_id <> $req_id
                RETURN other.request_id AS other_req_id,
                       other.conversation_id AS other_conv_id,
                       ocu.id AS other_cust_id,
                       sim
                ORDER BY sim DESC
                """,
                {"emb": req_embedding, "req_id": req_id},
            ).fetchall()
            for h in hits:
                sim = float(h["sim"])
                other_req = str(h["other_req_id"])
                other_conv = str(h["other_conv_id"] or "")
                other_cust = str(h["other_cust_id"] or "")

                if other_cust == cust_id and other_conv != conv_id and sim >= same_cust_threshold:
                    conn.execute(
                        """
                        MATCH (r1:Request {request_id: $r1}), (r2:Request {request_id: $r2})
                        MERGE (r1)-[rel:FOLLOWS_CUSTOMER_HISTORY]->(r2)
                        SET rel.similarity = $sim,
                            rel.scope = 'same_customer_cross_conversation',
                            rel.customer_id = $cust_id,
                            rel.method = 'rag_vector_threshold',
                            rel.company_id = $cid
                        """,
                        {
                            "r1": req_id,
                            "r2": other_req,
                            "sim": round(sim, 4),
                            "cust_id": cust_id,
                            "cid": cid,
                        },
                    )
                    rag_request_links.append(
                        {
                            "type": "FOLLOWS_CUSTOMER_HISTORY",
                            "to": other_req,
                            "other_cust": other_cust,
                            "similarity": round(sim, 4),
                        }
                    )
                elif other_cust != cust_id and sim >= request_threshold:
                    conn.execute(
                        """
                        MATCH (r1:Request {request_id: $r1}), (r2:Request {request_id: $r2})
                        MERGE (r1)-[rel:SIMILAR_REQUEST]->(r2)
                        SET rel.similarity = $sim,
                            rel.scope = 'cross_customer',
                            rel.method = 'rag_vector_threshold',
                            rel.company_id = $cid
                        """,
                        {
                            "r1": req_id,
                            "r2": other_req,
                            "sim": round(sim, 4),
                            "cid": cid,
                        },
                    )
                    rag_request_links.append(
                        {
                            "type": "SIMILAR_REQUEST",
                            "to": other_req,
                            "other_cust": other_cust,
                            "similarity": round(sim, 4),
                        }
                    )

        return {
            "request_id": req_id,
            "nodes_written": len(id_map),
            "edges_written": edges_written,
            "rag_issue_links": rag_issue_links,
            "rag_request_links": rag_request_links,
        }

    def _readonly_cypher(self, conn: Any, payload: dict[str, Any]) -> list[dict[str, Any]]:
        cypher = str(payload.get("query") or "").strip()
        if not cypher:
            raise ValueError("Empty Cypher query.")
        forbidden = _FORBIDDEN_WRITE_CYPHER_RE.search(cypher)
        if forbidden:
            raise ValueError(
                f"Write Cypher keyword '{forbidden.group(1)}' is blocked in read-only mode."
            )
        params = payload.get("params") or {}
        rows = conn.execute(cypher, params).fetchall()
        cleaned = []
        for row in rows:
            d = {}
            for k, v in dict(row).items():
                if isinstance(v, list) and len(v) > 50 and all(isinstance(x, (int, float)) for x in v[:5]):
                    d[k] = f"<vector:{len(v)}>"
                else:
                    d[k] = v
            cleaned.append(d)
        return cleaned

    def _get_visual_subgraph(self, conn: Any, payload: dict[str, Any]) -> dict[str, Any]:
        issue_slug = (payload.get("issue_slug") or "").strip() or None
        customer_id = (payload.get("customer_id") or "").strip() or None
        limit = min(int(payload.get("limit") or 80), 200)

        if issue_slug:
            rows = conn.execute(
                """
                MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[rep:REPORTS]->(i:Issue {slug: $slug})
                OPTIONAL MATCH (r)-[:TOUCHES_FEATURE]->(f:Feature)
                OPTIONAL MATCH (r)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
                OPTIONAL MATCH (r)-[lu:LACKED_USER_INFO]->(ug:UserInfoGap)
                OPTIONAL MATCH (r)-[ret:RETRIEVED]->(kc:KnowledgeChunk)
                OPTIONAL MATCH (r)-[hw:HANDLED_WITH]->(res:Resolution)
                OPTIONAL MATCH (r)-[:EXPRESSED]->(fb:Feedback)
                OPTIONAL MATCH (i)-[ri:RELATED_TO]-(other:Issue)
                OPTIONAL MATCH (r)-[sr:SIMILAR_REQUEST]-(r_sim:Request)
                OPTIONAL MATCH (r)-[fh:FOLLOWS_CUSTOMER_HISTORY]-(r_hist:Request)
                RETURN cu.id AS customer_id,
                       r.request_id AS request_id, r.conversation_id AS conversation_id,
                       r.status AS status, r.severity AS severity, r.escalation AS escalation,
                       r.created_day AS created_day, r.query_text AS query_text, r.summary AS req_summary,
                       i.slug AS issue_slug, i.title AS issue_title, i.category AS issue_category, i.owner_team AS owner_team,
                       f.slug AS feature_slug, f.name AS feature_name, f.area AS feature_area,
                       kg.slug AS gap_slug, kg.description AS gap_desc, kg.gap_type AS gap_type,
                       ug.slug AS ugap_slug, ug.description AS ugap_desc, ug.gap_category AS ugap_category,
                       ug.reply_pattern AS ugap_reply_pattern, lu.reply_quality AS ugap_reply_quality,
                       kc.chunk_id AS chunk_id, kc.document_title AS doc_title, kc.section AS doc_section,
                       res.slug AS res_slug, res.summary AS res_summary, hw.actor_type AS actor_type,
                       fb.slug AS fb_slug, fb.kind AS fb_kind, fb.summary AS fb_summary,
                       other.slug AS related_issue_slug, other.title AS related_issue_title, ri.similarity AS related_sim,
                       r_sim.request_id AS sim_request_id, sr.similarity AS sim_score,
                       r_hist.request_id AS hist_request_id, fh.similarity AS hist_score
                LIMIT $limit
                """,
                {"slug": issue_slug, "limit": limit},
            ).fetchall()
        elif customer_id:
            rows = conn.execute(
                """
                MATCH (cu:Customer {id: $cid})-[:SUBMITTED]->(r:Request)
                OPTIONAL MATCH (r)-[:REPORTS]->(i:Issue)
                OPTIONAL MATCH (r)-[:TOUCHES_FEATURE]->(f:Feature)
                OPTIONAL MATCH (r)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
                OPTIONAL MATCH (r)-[lu:LACKED_USER_INFO]->(ug:UserInfoGap)
                OPTIONAL MATCH (r)-[ret:RETRIEVED]->(kc:KnowledgeChunk)
                OPTIONAL MATCH (r)-[hw:HANDLED_WITH]->(res:Resolution)
                OPTIONAL MATCH (r)-[:EXPRESSED]->(fb:Feedback)
                OPTIONAL MATCH (r)-[fh:FOLLOWS_CUSTOMER_HISTORY]-(r_hist:Request)
                RETURN cu.id AS customer_id,
                       r.request_id AS request_id, r.conversation_id AS conversation_id,
                       r.status AS status, r.severity AS severity, r.escalation AS escalation,
                       r.created_day AS created_day, r.query_text AS query_text, r.summary AS req_summary,
                       i.slug AS issue_slug, i.title AS issue_title, i.category AS issue_category, i.owner_team AS owner_team,
                       f.slug AS feature_slug, f.name AS feature_name, f.area AS feature_area,
                       kg.slug AS gap_slug, kg.description AS gap_desc, kg.gap_type AS gap_type,
                       ug.slug AS ugap_slug, ug.description AS ugap_desc, ug.gap_category AS ugap_category,
                       ug.reply_pattern AS ugap_reply_pattern, lu.reply_quality AS ugap_reply_quality,
                       kc.chunk_id AS chunk_id, kc.document_title AS doc_title, kc.section AS doc_section,
                       res.slug AS res_slug, res.summary AS res_summary, hw.actor_type AS actor_type,
                       fb.slug AS fb_slug, fb.kind AS fb_kind, fb.summary AS fb_summary,
                       NULL AS related_issue_slug, NULL AS related_issue_title, NULL AS related_sim,
                       NULL AS sim_request_id, NULL AS sim_score,
                       r_hist.request_id AS hist_request_id, fh.similarity AS hist_score
                LIMIT $limit
                """,
                {"cid": customer_id, "limit": limit},
            ).fetchall()
        else:
            rows = conn.execute(
                """
                MATCH (cu:Customer)-[:SUBMITTED]->(r:Request)-[:REPORTS]->(i:Issue)
                OPTIONAL MATCH (r)-[:TOUCHES_FEATURE]->(f:Feature)
                OPTIONAL MATCH (r)-[:ENCOUNTERED_GAP]->(kg:KnowledgeGap)
                OPTIONAL MATCH (r)-[lu:LACKED_USER_INFO]->(ug:UserInfoGap)
                OPTIONAL MATCH (r)-[ret:RETRIEVED]->(kc:KnowledgeChunk)
                OPTIONAL MATCH (r)-[hw:HANDLED_WITH]->(res:Resolution)
                OPTIONAL MATCH (r)-[:EXPRESSED]->(fb:Feedback)
                OPTIONAL MATCH (i)-[ri:RELATED_TO]->(other:Issue)
                OPTIONAL MATCH (r)-[sr:SIMILAR_REQUEST]->(r_sim:Request)
                OPTIONAL MATCH (r)-[fh:FOLLOWS_CUSTOMER_HISTORY]->(r_hist:Request)
                RETURN cu.id AS customer_id,
                       r.request_id AS request_id, r.conversation_id AS conversation_id,
                       r.status AS status, r.severity AS severity, r.escalation AS escalation,
                       r.created_day AS created_day, r.query_text AS query_text, r.summary AS req_summary,
                       i.slug AS issue_slug, i.title AS issue_title, i.category AS issue_category, i.owner_team AS owner_team,
                       f.slug AS feature_slug, f.name AS feature_name, f.area AS feature_area,
                       kg.slug AS gap_slug, kg.description AS gap_desc, kg.gap_type AS gap_type,
                       ug.slug AS ugap_slug, ug.description AS ugap_desc, ug.gap_category AS ugap_category,
                       ug.reply_pattern AS ugap_reply_pattern, lu.reply_quality AS ugap_reply_quality,
                       kc.chunk_id AS chunk_id, kc.document_title AS doc_title, kc.section AS doc_section,
                       res.slug AS res_slug, res.summary AS res_summary, hw.actor_type AS actor_type,
                       fb.slug AS fb_slug, fb.kind AS fb_kind, fb.summary AS fb_summary,
                       other.slug AS related_issue_slug, other.title AS related_issue_title, ri.similarity AS related_sim,
                       r_sim.request_id AS sim_request_id, sr.similarity AS sim_score,
                       r_hist.request_id AS hist_request_id, fh.similarity AS hist_score
                ORDER BY r.escalation DESC, r.created_at DESC
                LIMIT $limit
                """,
                {"limit": limit},
            ).fetchall()

        nodes_by_id: dict[str, dict[str, Any]] = {}
        edges_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}

        def _add_node(nid: str, label: str, title: str, meta: dict[str, Any]):
            if nid not in nodes_by_id:
                clean_meta = {k: v for k, v in meta.items() if v is not None}
                nodes_by_id[nid] = {
                    "id": nid,
                    "label": label,
                    "title": title,
                    "meta": clean_meta,
                    "properties": clean_meta,
                }

        def _add_edge(src: str, tgt: str, rel_type: str, meta: dict[str, Any] | None = None):
            key = (src, tgt, rel_type)
            if key not in edges_by_key:
                clean_meta = {k: v for k, v in (meta or {}).items() if v is not None}
                edges_by_key[key] = {
                    "source": src,
                    "target": tgt,
                    "from": src,
                    "to": tgt,
                    "type": rel_type,
                    "meta": clean_meta,
                    "properties": clean_meta,
                }

        for row in rows:
            d = dict(row)
            cu_id = d.get("customer_id")
            req_id = d.get("request_id")
            if cu_id:
                _add_node(f"cu:{cu_id}", "Customer", cu_id, {"id": cu_id})
            if req_id:
                _add_node(
                    f"req:{req_id}",
                    "Request",
                    (d.get("req_summary") or d.get("query_text") or req_id)[:60],
                    {
                        "request_id": req_id,
                        "conversation_id": d.get("conversation_id"),
                        "status": d.get("status"),
                        "severity": d.get("severity"),
                        "escalation": bool(d.get("escalation")),
                        "created_day": d.get("created_day"),
                        "summary": d.get("req_summary"),
                    },
                )
            if cu_id and req_id:
                _add_edge(f"cu:{cu_id}", f"req:{req_id}", "SUBMITTED")

            if d.get("issue_slug"):
                islug = d["issue_slug"]
                _add_node(
                    f"iss:{islug}",
                    "Issue",
                    d.get("issue_title") or islug,
                    {
                        "slug": islug,
                        "title": d.get("issue_title"),
                        "category": d.get("issue_category"),
                        "owner_team": d.get("owner_team"),
                    },
                )
                if req_id:
                    _add_edge(f"req:{req_id}", f"iss:{islug}", "REPORTS")

            if d.get("feature_slug"):
                fslug = d["feature_slug"]
                _add_node(
                    f"feat:{fslug}",
                    "Feature",
                    d.get("feature_name") or fslug,
                    {"slug": fslug, "name": d.get("feature_name"), "area": d.get("feature_area")},
                )
                if req_id:
                    _add_edge(f"req:{req_id}", f"feat:{fslug}", "TOUCHES_FEATURE")
                if d.get("issue_slug"):
                    _add_edge(f"iss:{d['issue_slug']}", f"feat:{fslug}", "AFFECTS")

            if d.get("gap_slug"):
                gslug = d["gap_slug"]
                _add_node(
                    f"gap:{gslug}",
                    "KnowledgeGap",
                    (d.get("gap_desc") or gslug)[:60],
                    {"slug": gslug, "gap_type": d.get("gap_type"), "description": d.get("gap_desc")},
                )
                if req_id:
                    _add_edge(f"req:{req_id}", f"gap:{gslug}", "ENCOUNTERED_GAP")

            if d.get("ugap_slug"):
                ugslug = d["ugap_slug"]
                _add_node(
                    f"ugap:{ugslug}",
                    "UserInfoGap",
                    (d.get("ugap_desc") or ugslug)[:60],
                    {
                        "slug": ugslug,
                        "gap_category": d.get("ugap_category"),
                        "reply_pattern": d.get("ugap_reply_pattern"),
                        "description": d.get("ugap_desc"),
                    },
                )
                if req_id:
                    _add_edge(
                        f"req:{req_id}",
                        f"ugap:{ugslug}",
                        "LACKED_USER_INFO",
                        {"reply_quality": d.get("ugap_reply_quality")},
                    )

            if d.get("chunk_id"):
                cid_k = d["chunk_id"]
                _add_node(
                    f"kc:{cid_k}",
                    "KnowledgeChunk",
                    d.get("doc_section") or d.get("doc_title") or cid_k,
                    {"chunk_id": cid_k, "doc": d.get("doc_title"), "section": d.get("doc_section")},
                )
                if req_id:
                    _add_edge(f"req:{req_id}", f"kc:{cid_k}", "RETRIEVED")

            if d.get("res_slug"):
                rslug = d["res_slug"]
                _add_node(
                    f"res:{rslug}",
                    "Resolution",
                    d.get("res_summary") or rslug,
                    {"slug": rslug, "actor_type": d.get("actor_type"), "summary": d.get("res_summary")},
                )
                if req_id:
                    _add_edge(f"req:{req_id}", f"res:{rslug}", "HANDLED_WITH")

            if d.get("fb_slug"):
                fbslug = d["fb_slug"]
                _add_node(
                    f"fb:{fbslug}",
                    "Feedback",
                    d.get("fb_summary") or fbslug,
                    {"slug": fbslug, "kind": d.get("fb_kind"), "summary": d.get("fb_summary")},
                )
                if req_id:
                    _add_edge(f"req:{req_id}", f"fb:{fbslug}", "EXPRESSED")

            if d.get("issue_slug") and d.get("related_issue_slug"):
                other_slug = d["related_issue_slug"]
                _add_node(
                    f"iss:{other_slug}",
                    "Issue",
                    d.get("related_issue_title") or other_slug,
                    {"slug": other_slug, "title": d.get("related_issue_title")},
                )
                _add_edge(
                    f"iss:{d['issue_slug']}",
                    f"iss:{other_slug}",
                    "RELATED_TO",
                    {"similarity": d.get("related_sim")},
                )

            if req_id and d.get("sim_request_id"):
                sim_rid = d["sim_request_id"]
                if f"req:{sim_rid}" in nodes_by_id:
                    _add_edge(
                        f"req:{req_id}",
                        f"req:{sim_rid}",
                        "SIMILAR_REQUEST",
                        {"similarity": d.get("sim_score")},
                    )

            if req_id and d.get("hist_request_id"):
                hist_rid = d["hist_request_id"]
                if f"req:{hist_rid}" in nodes_by_id:
                    _add_edge(
                        f"req:{req_id}",
                        f"req:{hist_rid}",
                        "FOLLOWS_CUSTOMER_HISTORY",
                        {"similarity": d.get("hist_score")},
                    )

        return {
            "nodes": list(nodes_by_id.values()),
            "edges": list(edges_by_key.values()),
        }

    def _summary(self, conn: Any) -> dict[str, Any]:
        node_counts = {}
        for lbl in ALLOWED_LABELS:
            row = conn.execute(f"MATCH (n:{lbl}) RETURN count(n) AS c").single()
            node_counts[lbl] = int(row["c"]) if row else 0
        edge_counts = {}
        for rel in (
            *ALLOWED_RELS,
            "RELATED_TO",
            "SIMILAR_REQUEST",
            "FOLLOWS_CUSTOMER_HISTORY",
        ):
            row = conn.execute(f"MATCH ()-[r:{rel}]->() RETURN count(r) AS c").single()
            edge_counts[rel] = int(row["c"]) if row else 0
        return {
            "nodes": node_counts,
            "edges": edge_counts,
            "nodes_by_label": node_counts,
            "edges_by_type": edge_counts,
            "total_nodes": sum(node_counts.values()),
            "total_edges": sum(edge_counts.values()),
        }


class TenantRelateActorPool:
    """
    Manages isolated `<graph_dir>/<company_id>.rl` CompanyRelateActor instances.
    Supports `:memory:` mode in unit tests.
    """

    def __init__(
        self,
        base_dir: str | Path | None = None,
        *,
        embedding_service: AzureEmbeddingService | None = None,
        idle_ttl_seconds: float = 900.0,
        in_memory: bool = False,
    ):
        default_dir = Path(
            os.getenv("SUPPORT_INTELLIGENCE_DIR")
            or Path(__file__).resolve().parents[2] / "data" / "support_graphs"
        )
        self.base_dir = Path(base_dir) if base_dir is not None else default_dir
        self.embedding_service = embedding_service or AzureEmbeddingService()
        self.idle_ttl_seconds = idle_ttl_seconds
        self.in_memory = in_memory
        self._lock = Lock()
        self._actors: dict[str, CompanyRelateActor] = {}

    @staticmethod
    def validate_company_id(company_id: str) -> str:
        cid = (company_id or "").strip().lower()
        if not _SAFE_COMPANY_RE.match(cid):
            raise ValueError(f"Invalid company_id for graph path: '{company_id}'")
        return cid

    def db_path(self, company_id: str) -> Path:
        cid = self.validate_company_id(company_id)
        return self.base_dir / f"{cid}.rl"

    def graph_file_exists(self, company_id: str) -> bool:
        if self.in_memory:
            return self.validate_company_id(company_id) in self._actors
        return self.db_path(company_id).exists()

    def _get_actor(self, company_id: str) -> CompanyRelateActor:
        cid = self.validate_company_id(company_id)
        self.evict_idle()
        with self._lock:
            actor = self._actors.get(cid)
            if actor is None:
                target = ":memory:" if self.in_memory else self.db_path(cid)
                actor = CompanyRelateActor(target, self.embedding_service)
                self._actors[cid] = actor
            return actor

    def evict_idle(self, max_idle_seconds: float | None = None) -> int:
        if self.in_memory:
            return 0
        ttl = self.idle_ttl_seconds if max_idle_seconds is None else max_idle_seconds
        if ttl <= 0:
            return 0
        now = time.monotonic()
        stale: list[tuple[str, CompanyRelateActor]] = []
        with self._lock:
            for cid, actor in list(self._actors.items()):
                if now - actor.last_used_at > ttl:
                    stale.append((cid, self._actors.pop(cid)))
        for _, actor in stale:
            try:
                actor.close()
            except Exception:
                pass
        return len(stale)

    def reset_company_graph(self, company_id: str) -> None:
        cid = self.validate_company_id(company_id)
        with self._lock:
            actor = self._actors.pop(cid, None)
        if actor is not None:
            actor.close()
        if not self.in_memory:
            base = self.db_path(cid)
            for suffix in ("", ".wal", "-wal", ".lock"):
                p = Path(f"{base}{suffix}")
                if p.exists():
                    try:
                        p.unlink()
                    except Exception:
                        pass

    def close_all(self) -> None:
        with self._lock:
            actors = list(self._actors.values())
            self._actors.clear()
        for actor in actors:
            try:
                actor.close()
            except Exception as exc:
                logger.warning("Failed closing Relate actor cleanly: %s", exc)

    def hybrid_candidates(
        self,
        company_id: str,
        issue_query: str,
        gap_query: str | None = None,
        limit: int = 8,
    ) -> dict[str, Any]:
        return self._get_actor(company_id).submit(
            "hybrid_candidates",
            {"issue_query": issue_query, "gap_query": gap_query or issue_query, "limit": limit},
        )

    def graphrag_search_and_expand(
        self,
        company_id: str,
        query: str,
        label: str = "Issue",
        limit: int = 5,
    ) -> dict[str, Any]:
        return self._get_actor(company_id).submit(
            "graphrag_expand",
            {"query": query, "label": label, "limit": limit},
        )

    def ingest_subgraph_and_crosslink(
        self,
        company_id: str,
        subgraph: dict[str, Any],
        *,
        issue_rag_threshold: float | None = None,
        request_rag_threshold: float | None = None,
        same_customer_threshold: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"subgraph": subgraph}
        if issue_rag_threshold is not None:
            payload["issue_rag_threshold"] = issue_rag_threshold
        if request_rag_threshold is not None:
            payload["request_rag_threshold"] = request_rag_threshold
        if same_customer_threshold is not None:
            payload["same_customer_threshold"] = same_customer_threshold
        return self._get_actor(company_id).submit("ingest_subgraph", payload)

    def readonly_cypher(
        self,
        company_id: str,
        query: str,
        params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        return self._get_actor(company_id).submit(
            "readonly_cypher",
            {"query": query, "params": params or {}},
        )

    def get_visual_subgraph(
        self,
        company_id: str,
        *,
        issue_slug: str | None = None,
        customer_id: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        return self._get_actor(company_id).submit(
            "visual_subgraph",
            {"issue_slug": issue_slug, "customer_id": customer_id, "limit": limit},
        )

    def summary(self, company_id: str) -> dict[str, Any]:
        return self._get_actor(company_id).submit("summary", {})

    def rebuild_company_graph(self, company_id: str, subgraphs: list[dict[str, Any]]) -> dict[str, Any]:
        self.reset_company_graph(company_id)
        ingested = 0
        for sg in subgraphs:
            if not isinstance(sg, dict):
                continue
            self.ingest_subgraph_and_crosslink(company_id, sg)
            ingested += 1
        return {"rebuilt_requests": ingested, "summary": self.summary(company_id)}
