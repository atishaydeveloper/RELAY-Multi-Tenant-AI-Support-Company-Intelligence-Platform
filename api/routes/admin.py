import logging
import uuid
from typing import Any
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    UploadFile,
    File,
    Form,
    BackgroundTasks,
    Query,
)
from customer_support.api.services.auth import (
    get_current_admin,
    get_admin_access,
    require_admin,
    require_superadmin,
    require_company_admin,
)
from customer_support.api.services.admin_auth_service import (
    DuplicateAdminError,
    InviteRequiredError,
    authenticate_company_admin,
    create_company_invite,
    register_company_admin,
)
from customer_support.api.schemas.admin import (
    AdminLoginRequest,
    AdminRegisterRequest,
    CompanyResponse,
    CompanyPatchRequest,
    CompanyCreateRequest,
    PromptResponse,
    PromptPatchRequest,
    DocumentResponse,
    ToggleDocumentRequest,
)
from customer_support.api.services.company_service import (
    get_all_companies,
    get_company,
    update_company,
    create_company,
)
from customer_support.api.services.metrics_service import (
    get_company_metrics,
    get_company_conversations,
)
from customer_support.api.services.prompt_service import (
    get_company_prompts,
    get_company_prompt,
    update_company_prompt,
    seed_default_prompts_for_company,
)
from customer_support.api.services.knowledge_service import (
    get_company_documents,
    create_document_record,
    update_document_status,
    toggle_document_active,
    sync_document_active_in_search,
)
from customer_support.ingestion.pipeline import process_and_ingest_pdf

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
)

admin_auth_router = APIRouter(
    prefix="/api/admin/auth",
    tags=["admin-auth"],
)

public_companies_router = APIRouter(
    prefix="/api",
    tags=["public"],
)


def _get_admin_pool(request: Request):
    return getattr(request.app.state, "admin_db_pool", None) or request.app.state.db_pool


# ---------------------------------------------------------------------------
# Dedicated Admin Authentication (Isolated from Customer Auth DB)
# ---------------------------------------------------------------------------
@admin_auth_router.post("/login")
async def admin_login(
    payload: AdminLoginRequest,
    request: Request,
):
    app_pool = request.app.state.db_pool
    admin_pool = _get_admin_pool(request)
    result = authenticate_company_admin(
        admin_pool,
        app_pool,
        company_id=payload.company_id,
        email=payload.email,
        password=payload.password,
    )
    if not result:
        raise HTTPException(
            status_code=401,
            detail="Invalid Company ID, email, or password.",
        )
    return result


@admin_auth_router.post("/register", status_code=201)
async def admin_register(
    payload: AdminRegisterRequest,
    request: Request,
):
    app_pool = request.app.state.db_pool
    admin_pool = _get_admin_pool(request)
    try:
        return register_company_admin(
            app_pool,
            admin_pool,
            company_id=payload.company_id,
            email=payload.email,
            password=payload.password,
            full_name=payload.full_name,
            company_name=payload.company_name,
            domain=payload.domain,
            support_email=payload.support_email,
            tagline=payload.tagline,
            greeting=payload.greeting,
            index=payload.index,
            invite_code=payload.invite_code,
        )
    except InviteRequiredError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DuplicateAdminError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Public Company Directory (used by customer portal landing page)
# ---------------------------------------------------------------------------
@public_companies_router.get("/companies", response_model=list[CompanyResponse])
async def list_public_companies(request: Request):
    pool = request.app.state.db_pool
    return get_all_companies(pool)


# ---------------------------------------------------------------------------
# Admin Identity / Access Check
# ---------------------------------------------------------------------------
@router.get("/me")
async def get_admin_me(
    request: Request,
    current_user: dict = Depends(get_current_admin),
):
    access = get_admin_access(request, current_user)
    return {
        "user_id": access["user_id"],
        "email": access["email"],
        "full_name": access.get("full_name"),
        "company_id": access.get("company_id"),
        "is_admin": access["is_admin"],
        "is_superadmin": access["is_superadmin"],
        "allowed_companies": access["allowed_companies"],
    }


@router.post("/companies/{company_id}/invites", status_code=201)
async def post_company_invite(
    company_id: str,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    admin_pool = _get_admin_pool(request)
    return create_company_invite(
        admin_pool,
        company_id=company_id,
        created_by_admin_id=access["user_id"],
    )


# ---------------------------------------------------------------------------
# Companies
# ---------------------------------------------------------------------------
@router.get("/companies", response_model=list[CompanyResponse])
async def list_companies(
    request: Request,
    access: dict = Depends(require_admin),
):
    pool = request.app.state.db_pool
    companies = get_all_companies(pool)
    if access["is_superadmin"]:
        return companies
    allowed = set(access["allowed_companies"])
    return [c for c in companies if c.get("id") in allowed]

@router.post("/companies", response_model=CompanyResponse, status_code=201)
async def post_company(
    payload: CompanyCreateRequest,
    request: Request,
    access: dict = Depends(require_superadmin),
):
    pool = request.app.state.db_pool
    existing = get_company(pool, payload.id)
    if existing:
        raise HTTPException(status_code=409, detail=f"Company with id '{payload.id}' already exists.")
    comp_data = payload.model_dump(by_alias=False, exclude_none=True)
    created = create_company(pool, comp_data)
    # Seed default prompt templates from Crackers for this new company
    try:
        seed_default_prompts_for_company(pool, payload.id)
    except Exception as exc:
        logger.warning("Failed to seed default prompts for company %s: %s", payload.id, exc)
    return created

@router.get("/companies/{company_id}", response_model=CompanyResponse)
async def get_company_detail(
    company_id: str,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    comp = get_company(pool, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Company not found")
    return comp

@router.patch("/companies/{company_id}", response_model=CompanyResponse)
async def patch_company(
    company_id: str,
    payload: CompanyPatchRequest,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    comp = update_company(pool, company_id, payload.model_dump(exclude_unset=True))
    if not comp:
        raise HTTPException(status_code=404, detail="Company not found")
    return comp

# ---------------------------------------------------------------------------
# Metrics & Conversations
# ---------------------------------------------------------------------------
@router.get("/companies/{company_id}/metrics")
async def get_metrics(
    company_id: str,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    return get_company_metrics(pool, company_id)

@router.get("/companies/{company_id}/conversations")
async def list_conversations(
    company_id: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    return get_company_conversations(pool, company_id, limit, offset)

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------
@router.get("/companies/{company_id}/prompts", response_model=list[PromptResponse])
async def list_prompts(
    company_id: str,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    company_info = get_company(pool, company_id)
    return get_company_prompts(pool, company_id, company_info=company_info)

@router.patch("/companies/{company_id}/prompts/{prompt_key}", response_model=PromptResponse)
async def patch_prompt(
    company_id: str,
    prompt_key: str,
    payload: PromptPatchRequest,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    company_info = get_company(pool, company_id)
    res = update_company_prompt(
        pool,
        company_id,
        prompt_key,
        payload.template,
        company_info=company_info,
    )
    if not res:
        raise HTTPException(status_code=404, detail="Prompt not found")
    return res

# ---------------------------------------------------------------------------
# Knowledge Base & Document Ingestion
# ---------------------------------------------------------------------------
@router.get("/companies/{company_id}/knowledge", response_model=list[DocumentResponse])
async def list_knowledge_documents(
    company_id: str,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    return get_company_documents(pool, company_id)

@router.patch("/companies/{company_id}/knowledge/{document_id}")
async def patch_document_active(
    company_id: str,
    document_id: str,
    payload: ToggleDocumentRequest,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    res = toggle_document_active(pool, company_id, document_id, payload.active)
    if not res:
        raise HTTPException(status_code=404, detail="Document not found")

    synced_chunks = 0
    try:
        comp = get_company(pool, company_id)
        synced_chunks = sync_document_active_in_search(
            company_id=company_id,
            document_id=document_id,
            active=payload.active,
            index_name=comp.get("index") if isinstance(comp, dict) else None,
        )
    except Exception as exc:
        logger.warning(
            "Failed to sync document active state in Azure AI Search for %s/%s: %s",
            company_id,
            document_id,
            exc,
        )

    return {**res, "syncedChunks": synced_chunks}

def _run_ingest_job(pool, pdf_bytes: bytes, file_name: str, company_id: str, document_id: str, title: str):
    try:
        result = process_and_ingest_pdf(
            pdf_bytes=pdf_bytes,
            file_name=file_name,
            company_id=company_id,
            document_id=document_id,
            title=title,
        )
        update_document_status(
            pool=pool,
            document_id=document_id,
            status="indexed",
            pages=result["pages"],
            chunks=result["chunks"],
        )
        logger.info("Successfully ingested PDF %s for company %s", file_name, company_id)
    except Exception as exc:
        logger.exception("Failed to ingest PDF %s: %s", file_name, exc)
        update_document_status(
            pool=pool,
            document_id=document_id,
            status="failed",
            error_message=str(exc),
        )

@router.post("/companies/{company_id}/knowledge/upload", response_model=DocumentResponse)
async def upload_knowledge_document(
    company_id: str,
    background_tasks: BackgroundTasks,
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    category: str | None = Form(default="General"),
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    comp = get_company(pool, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Company not found")

    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    pdf_bytes = await file.read()
    if len(pdf_bytes) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="PDF exceeds 25 MB limit.")

    document_id = f"doc-{uuid.uuid4().hex[:10]}"
    doc_title = title or file.filename.replace(".pdf", "").replace("_", " ").title()

    # Create document record as 'processing'
    record = create_document_record(pool, {
        "id": document_id,
        "company_id": company_id,
        "title": doc_title,
        "file_name": file.filename,
        "version": "1.0",
        "pages": 0,
        "chunks": 0,
        "status": "processing",
        "active": True,
        "category": category or "General",
        "storage_path": None,
    })

    # Schedule background ingestion
    background_tasks.add_task(
        _run_ingest_job,
        pool=pool,
        pdf_bytes=pdf_bytes,
        file_name=file.filename,
        company_id=company_id,
        document_id=document_id,
        title=doc_title,
    )

    return record


# ---------------------------------------------------------------------------
# Support Intelligence Graph Endpoints
# ---------------------------------------------------------------------------

from customer_support.api.schemas.intelligence import (
    IntelligenceChatRequest,
    IntelligenceChatResponse,
    IntelligenceOverviewResponse,
    IntelligenceSubgraphResponse,
    IntelligenceSyncRequest,
    IntelligenceSyncResponse,
    KbDraftRequest,
    KbDraftResponse,
)
from customer_support.api.services.graph_engine import TenantRelateActorPool
from customer_support.api.services.intelligence_chat_service import (
    answer_intelligence_query,
    generate_kb_draft,
    get_intelligence_overview,
    rebuild_or_sync_company_intelligence,
)
from customer_support.api.services.intelligence_extractor import (
    ensure_company_graph_ready,
    is_intelligence_enabled,
)


def _require_intelligence_graph_pool(request: Request) -> TenantRelateActorPool:
    if not is_intelligence_enabled():
        raise HTTPException(status_code=503, detail="Support Intelligence Graph is disabled.")
    graph_pool = getattr(request.app.state, "graph_pool", None)
    if graph_pool is None:
        graph_pool = TenantRelateActorPool()
        request.app.state.graph_pool = graph_pool
    return graph_pool


@router.get(
    "/companies/{company_id}/intelligence/overview",
    response_model=IntelligenceOverviewResponse,
)
def get_company_intelligence_overview(
    company_id: str,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    comp = get_company(pool, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Company not found")
    graph_pool = _require_intelligence_graph_pool(request)
    try:
        return get_intelligence_overview(pool, graph_pool, company_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to load intelligence overview for %s", company_id)
        raise HTTPException(status_code=500, detail=f"Failed to load overview: {exc}") from exc


@router.get(
    "/companies/{company_id}/intelligence/subgraph",
    response_model=IntelligenceSubgraphResponse,
)
def get_company_intelligence_subgraph(
    company_id: str,
    request: Request,
    issue_slug: str | None = Query(default=None),
    customer_id: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=200),
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    comp = get_company(pool, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Company not found")
    graph_pool = _require_intelligence_graph_pool(request)
    try:
        ensure_company_graph_ready(pool, graph_pool, company_id)
        sub = graph_pool.get_visual_subgraph(
            company_id,
            issue_slug=issue_slug,
            customer_id=customer_id,
            limit=limit,
        )
        return {
            "company_id": company_id,
            "nodes": sub.get("nodes") or [],
            "edges": sub.get("edges") or [],
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to load intelligence subgraph for %s", company_id)
        raise HTTPException(status_code=500, detail=f"Failed to load subgraph: {exc}") from exc


@router.post(
    "/companies/{company_id}/intelligence/chat",
    response_model=IntelligenceChatResponse,
)
def post_company_intelligence_chat(
    company_id: str,
    payload: IntelligenceChatRequest,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    comp = get_company(pool, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Company not found")
    graph_pool = _require_intelligence_graph_pool(request)
    history = [{"role": h.role, "content": h.content} for h in payload.history]
    try:
        return answer_intelligence_query(
            pool,
            graph_pool,
            company_id,
            query=payload.query,
            history=history,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Intelligence chat failed for %s", company_id)
        raise HTTPException(status_code=500, detail=f"Intelligence query failed: {exc}") from exc


@router.post(
    "/companies/{company_id}/intelligence/kb-draft",
    response_model=KbDraftResponse,
)
def post_company_intelligence_kb_draft(
    company_id: str,
    payload: KbDraftRequest,
    request: Request,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    comp = get_company(pool, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Company not found")
    graph_pool = _require_intelligence_graph_pool(request)
    try:
        return generate_kb_draft(
            pool,
            graph_pool,
            company_id,
            issue_slug=payload.issue_slug,
            gap_slug=payload.gap_slug,
            extra_context=payload.extra_context,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Intelligence KB draft failed for %s", company_id)
        raise HTTPException(status_code=500, detail=f"KB draft generation failed: {exc}") from exc


@router.post(
    "/companies/{company_id}/intelligence/sync",
    response_model=IntelligenceSyncResponse,
)
def post_company_intelligence_sync(
    company_id: str,
    request: Request,
    payload: IntelligenceSyncRequest | None = None,
    access: dict = Depends(require_company_admin),
):
    pool = request.app.state.db_pool
    comp = get_company(pool, company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Company not found")
    graph_pool = _require_intelligence_graph_pool(request)
    body = payload or IntelligenceSyncRequest()
    try:
        return rebuild_or_sync_company_intelligence(
            pool,
            graph_pool,
            company_id,
            limit=body.limit,
            rebuild=body.rebuild,
            reextract=body.reextract,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Intelligence sync failed for %s", company_id)
        raise HTTPException(status_code=500, detail=f"Intelligence sync failed: {exc}") from exc
