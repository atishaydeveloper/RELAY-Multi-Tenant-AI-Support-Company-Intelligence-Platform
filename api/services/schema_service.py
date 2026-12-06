import logging

logger = logging.getLogger(__name__)


def ensure_runtime_schema(pool) -> None:
    """
    Idempotently apply additive runtime schema updates required for P0/P1 features:
    - Customer name/email columns on conversation_ownership
    - public.company_admins table for tenant-scoped RBAC
    - public.request_diagnostics table for structured diagnostics persistence
    - Performance indexes for cross-conversation history and diagnostics queries
    """
    if not pool or not hasattr(pool, "connection"):
        return

    statements = [
        """
        ALTER TABLE public.conversation_ownership
        ADD COLUMN IF NOT EXISTS customer_name TEXT;
        """,
        """
        ALTER TABLE public.conversation_ownership
        ADD COLUMN IF NOT EXISTS customer_email TEXT;
        """,
        """
        CREATE TABLE IF NOT EXISTS public.company_admins (
            id BIGSERIAL PRIMARY KEY,
            user_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'admin',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (user_id, company_id)
        );
        """,
        """
        CREATE TABLE IF NOT EXISTS public.request_diagnostics (
            request_id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            company_id TEXT NOT NULL DEFAULT 'crackers',
            intent TEXT,
            severity SMALLINT,
            action TEXT,
            resolution_status TEXT,
            customer_satisfaction TEXT,
            escalation BOOLEAN DEFAULT FALSE,
            customer_effort TEXT,
            reasoning TEXT,
            search_query TEXT,
            collected_information JSONB NOT NULL DEFAULT '{}'::jsonb,
            unavailable_information JSONB NOT NULL DEFAULT '[]'::jsonb,
            gaps JSONB NOT NULL DEFAULT '[]'::jsonb,
            evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_request_diagnostics_conv_updated
        ON public.request_diagnostics (conversation_id, updated_at DESC);
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_request_diagnostics_company
        ON public.request_diagnostics (company_id, updated_at DESC);
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_conv_ownership_user_company
        ON public.conversation_ownership (user_id, company_id, updated_at DESC);
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_conv_precontext_conv_created
        ON public.conversation_precontext (conversation_id, created_at DESC);
        """,
        """
        CREATE TABLE IF NOT EXISTS public.support_intelligence_subgraphs (
            request_id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            company_id TEXT NOT NULL DEFAULT 'crackers',
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            subgraph_json JSONB,
            rag_links JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_si_subgraphs_company_status
        ON public.support_intelligence_subgraphs (company_id, status, updated_at DESC);
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_si_subgraphs_conv
        ON public.support_intelligence_subgraphs (conversation_id);
        """,
    ]

    try:
        with pool.connection() as conn:
            for stmt in statements:
                conn.execute(stmt)
        logger.info("Runtime database schema verified.")
    except Exception as exc:
        logger.warning("Runtime schema ensure encountered a non-fatal error: %s", exc)
