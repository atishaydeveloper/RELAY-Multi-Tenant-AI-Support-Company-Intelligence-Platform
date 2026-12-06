import os
from pathlib import Path
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from langgraph.checkpoint.postgres import PostgresSaver

from customer_support.api.routes.chat import router as chat_router
from customer_support.api.routes.admin import (
    admin_auth_router,
    router as admin_router,
    public_companies_router,
)
from customer_support.api.services import graph as graph_service
from customer_support.api.services.admin_auth_service import ensure_admin_schema
from customer_support.api.services.schema_service import ensure_runtime_schema
from customer_support.api.middleware.rate_limit import RateLimitMiddleware
from customer_support.api.utils.logging import setup_structured_logging

load_dotenv()
setup_structured_logging(json_format=False)


@asynccontextmanager
async def lifespan(app: FastAPI):

    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL not configured.")

    pool = ConnectionPool(
        conninfo=database_url,
        min_size=1,
        max_size=10,
        timeout=10.0,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
        },
        open=False,
    )

    admin_database_url = os.getenv("ADMIN_DATABASE_URL")
    admin_pool = None

    try:
        pool.open(wait=True)

        checkpointer = PostgresSaver(pool)

        checkpointer.setup()

        ensure_runtime_schema(pool)

        if admin_database_url:
            admin_pool = ConnectionPool(
                conninfo=admin_database_url,
                min_size=1,
                max_size=5,
                timeout=10.0,
                kwargs={
                    "autocommit": True,
                    "prepare_threshold": 0,
                    "row_factory": dict_row,
                },
                open=False,
            )
            admin_pool.open(wait=True)
            app.state.admin_db_pool = admin_pool
        else:
            app.state.admin_db_pool = pool

        ensure_admin_schema(app.state.admin_db_pool)

        graph_service.api_graph = graph_service.build_api_graph(checkpointer=checkpointer)

        app.state.db_pool = pool

        from customer_support.api.services.graph_engine import TenantRelateActorPool
        from customer_support.api.services.chat_service import set_graph_pool
        from customer_support.api.services.intelligence_extractor import (
            schedule_startup_backfill,
        )

        graph_pool = TenantRelateActorPool()
        app.state.graph_pool = graph_pool
        set_graph_pool(graph_pool)
        schedule_startup_backfill(pool, graph_pool)

        print("Supabase PostgreSQL connected.")
        print("LangGraph PostgreSQL checkpointer initialized.")

        yield

    finally:
        existing_graph_pool = getattr(app.state, "graph_pool", None)
        if existing_graph_pool is not None:
            try:
                from customer_support.api.services.chat_service import set_graph_pool

                set_graph_pool(None)
                existing_graph_pool.close_all()
            except Exception as exc:
                print(f"Warning closing RelateDB graph pool: {exc}")
        if admin_pool is not None:
            admin_pool.close()
        pool.close()
        print("PostgreSQL connection pool closed.")


app = FastAPI(
    title="Relay — Multi-Tenant AI Support & Company Intelligence API",
    description="Instant KB-grounded support for customers. Live prompt control, escalation auditing, and GraphRAG intelligence for your company.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(RateLimitMiddleware, requests_per_minute=120)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8080",
        "http://127.0.0.1:8080",
        "http://localhost:8081",
        "http://127.0.0.1:8081",
        "http://localhost:8082",
        "http://127.0.0.1:8082",
    ],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

app.include_router(chat_router)
app.include_router(public_companies_router)
app.include_router(admin_auth_router)
app.include_router(admin_router)


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "customer-support-api",
    }


# @app.get("/debug/conversations/{conversation_id}")
# def debug_conversation(conversation_id: str):

#     api_graph = graph_service.api_graph

#     config = {
#         "configurable": {
#             "thread_id": conversation_id
#         }
#     }

#     state = api_graph.get_state(config)

#     return {
#         "graph_id": id(api_graph),
#         "checkpointer_id": id(api_graph.checkpointer),
#         "has_checkpoint": bool(state.values),
#         "next_nodes": list(state.next),
#         "tasks": [
#             {
#                 "name": task.name,
#                 "interrupts": [
#                     item.value for item in task.interrupts
#                 ],
#             }
#             for task in state.tasks
#         ],
#     }