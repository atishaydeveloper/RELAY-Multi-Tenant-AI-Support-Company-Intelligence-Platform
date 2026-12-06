import json
import logging
import traceback
from typing import Any

logger = logging.getLogger("relay.chat_service")

def _format_sse(event: str, data: dict) -> str:
    return (
        f"event: {event}\n"
        f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
    )

from uuid import uuid4

from langgraph.types import interrupt, Command
from langchain_core.messages import HumanMessage, AIMessage

from customer_support.api.schemas.requests import (
    StartConversationRequest,
    ContinueConversationRequest,
)
from customer_support.api.schemas.responses import (
    ChatResponse,
    ConversationDetailResponse,
    ConversationMessage,
)

from customer_support.api.services.company_service import get_company
from customer_support.api.services.ownership_service import (
    register_conversation,
    verify_conversation_owner,
    update_conversation_metadata,
    get_conversation_metadata,
)
from customer_support.api.services.request_service import (
    create_request,
    update_request,
    get_processing_requests,
    get_request_by_idempotency_key,
    reap_stale_processing_requests,
)
from customer_support.api.services.precontext_service import (
    precontext,
    save_precontext,
    get_conversation_precontext,
    get_customer_history_precontext,
)
from customer_support.api.services.prompt_service import (
    get_rendered_company_prompts,
)
from customer_support.api.services.diagnostics_service import (
    save_request_diagnostics,
)
from customer_support.api.services.message_service import (
    save_messages,
    get_conversation_messages,
    get_last_assistant_message_for_request,
)
from customer_support.api.services.storage_service import (
    create_image_signed_url,
)
from customer_support.api.services.image_processing_service import (
    process_uploaded_image,
)
from customer_support.api.services.request_router import (
    route_conversation_message,
    RouterDecision,
)


def _resolve_user_info(
    current_user: dict | None,
    user_id: str | None,
) -> tuple[str, str, str]:
    resolved_id = user_id
    email = "customer@example.com"
    name = "Customer"

    if current_user:
        resolved_id = current_user.get("id") or resolved_id
        email = current_user.get("email") or email
        user_meta = current_user.get("user_metadata") or {}
        name = (
            user_meta.get("full_name")
            or user_meta.get("name")
            or name
        )

    if not resolved_id:
        raise ValueError("User identification is missing.")

    return resolved_id, email, name


def _build_customer_input(
    text: str,
    image_analysis: str | None = None,
) -> dict:
    text = text.strip()

    image_analysis = (
        image_analysis.strip()
        if image_analysis
        else ""
    )

    parts = []

    if text:
        parts.append(f"Customer message:\n{text}")

    if image_analysis:
        parts.append(
            f"Image analysis:\n{image_analysis}"
        )

    return {
        "text": text,
        "image_analysis": image_analysis,
        "combined_text": "\n\n".join(parts),
    }


def api_wait_for_customer(state: dict) -> dict:
    """
    Pause the workflow and wait for the customer's response.
    Supports text, image, or text with image.
    """

    messages = state.get("messages", [])

    if not messages:
        raise ValueError("Conversation history is empty.")

    followup_question = messages[-1].content

    customer_input = interrupt({
        "type": "customer_input_required",
        "message": followup_question,
        "max_length": 500,
        "accepts_image": True,
    })

    if not isinstance(customer_input, dict):
        raise ValueError("Invalid customer input.")

    query = customer_input.get("message", "")

    if not isinstance(query, str):
        raise ValueError("Customer response must be a string.")

    query = query.strip()

    storage_path = customer_input.get("storage_path")
    image_analysis = customer_input.get("image_analysis")

    if len(query) > 500:
        raise ValueError("Customer response cannot exceed 500 characters.")

    if storage_path is not None and not isinstance(storage_path, str):
        raise ValueError("Invalid image storage path.")

    if image_analysis is not None and not isinstance(image_analysis, str):
        raise ValueError("Invalid image analysis.")

    if not query and not storage_path:
        raise ValueError("Customer response must contain text or an image.")

    customer_message = HumanMessage(
        content=query,
        additional_kwargs={
            "storage_path": storage_path
        } if storage_path else {},
    )

    context_updates = []

    if query:
        context_updates.append({
            "agent": "customer",
            "message": query,
        })

    if image_analysis:
        context_updates.append({
            "agent": "image_analyser",
            "type": "image_analysis",
            "message": (
                "Analysis of the screenshot provided by the user:\n"
                + image_analysis
            ),
        })

    updates = {
        "messages": [customer_message],
        "customer_input": _build_customer_input(
            query,
            image_analysis,
        ),
        "context": state.get("context", []) + context_updates,
    }
    if "company_id" in customer_input and customer_input["company_id"]:
        updates["company_id"] = customer_input["company_id"]
    if "company_info" in customer_input and customer_input["company_info"] is not None:
        updates["company_info"] = customer_input["company_info"]
    if "company_prompts" in customer_input and customer_input["company_prompts"] is not None:
        updates["company_prompts"] = customer_input["company_prompts"]

    return updates


def _get_config(
    thread_id: str,
    conversation_id: str | None = None,
    user_id: str | None = None,
    company_id: str | None = None,
    tags: list[str] | None = None,
) -> dict:
    metadata: dict[str, Any] = {
        "request_id": thread_id,
    }
    if conversation_id:
        metadata["conversation_id"] = conversation_id
    if user_id:
        metadata["user_id"] = user_id
    if company_id:
        metadata["company_id"] = company_id

    run_tags = ["relay", "customer_support"]
    if company_id:
        run_tags.append(f"company:{company_id}")
    if tags:
        run_tags.extend(tags)

    return {
        "configurable": {
            "thread_id": thread_id,
        },
        "metadata": metadata,
        "tags": run_tags,
    }

def _build_chat_response(
    conversation_id: str,
    result: dict,
) -> ChatResponse:
    # Check whether LangGraph paused for customer input.

    interrupts = result.get("__interrupt__", [])

    if interrupts:
        payload = interrupts[0].value

        return ChatResponse(
            conversation_id=conversation_id,
            status="awaiting_input",
            message=payload.get("message"),
            requires_input=True,
            input_metadata=payload,
        )

    # Extract the latest customer-facing assistant response.
    messages = result.get("messages", [])

    latest_message = next(
        (
            msg
            for msg in reversed(messages)
            if isinstance(msg, AIMessage)
        ),
        None,
    )

    # print("DEBUG — Latest message type:", type(latest_message))


    return ChatResponse(
        conversation_id=conversation_id,
        status=result.get("status") or "completed",
        message=latest_message.content if latest_message else None,
        requires_input=False,
    )

def _extract_persistable_messages(
    messages: list,
) -> list[dict]:
    """
    Extract customer-visible messages from LangGraph state.
    """

    persistable_messages = []

    for message in messages:

        if isinstance(message, HumanMessage):
            role = "user"

        elif isinstance(message, AIMessage):
            role = "assistant"

        else:
            continue

        content = message.content

        if not isinstance(content, str):
            content = str(content)

        storage_path = (
            message.additional_kwargs.get("storage_path")
            if role == "user"
            else None
        )

        persistable_messages.append({
            "role": role,
            "content": content,
            "storage_path": storage_path,
        })

    return persistable_messages

def _save_conversation_metadata(
    pool,
    conversation_id: str,
    response: ChatResponse,
) -> None:
    """
    Persist conversation status and latest message preview.
    """

    preview = response.message

    if preview:
        preview = preview[:200]

    update_conversation_metadata(
        pool=pool,
        conversation_id=conversation_id,
        status=response.status,
        last_message_preview=preview,
    )

def _load_tenant_context(
    pool,
    company_id: str,
) -> tuple[dict | None, dict[str, str]]:
    """
    Load company profile and rendered company-specific prompts from PostgreSQL.
    """
    if not pool or not hasattr(pool, "connection"):
        return None, {}
    company_info = get_company(pool, company_id)
    if not isinstance(company_info, dict):
        company_info = None
    company_prompts = get_rendered_company_prompts(pool, company_id, company_info)
    return company_info, company_prompts


def _build_precontext_entries(
    pool,
    *,
    user_id: str,
    company_id: str,
    conversation_id: str | None = None,
) -> list[dict]:
    """
    Build initial context entries from:
    1. Completed/escalated requests earlier in the same conversation (if any).
    2. Completed/escalated requests from prior conversations for this user & company.
    """
    entries: list[dict] = []

    if conversation_id:
        precontexts = get_conversation_precontext(
            pool, conversation_id, limit=3
        )
        if precontexts:
            summaries = "\n\n".join(
                f"Previous Request ({p.get('intent', 'General')}):\n"
                f"Query: {p.get('original_query', {}).get('text', '')}\n"
                f"Summary: {p.get('summary', '')}"
                for p in precontexts
            )
            entries.append({
                "agent": "precontext",
                "type": "conversation_history",
                "message": (
                    "Historical context from completed requests in this conversation:\n"
                    + summaries
                ),
            })

    prior_history = get_customer_history_precontext(
        pool,
        user_id=user_id,
        company_id=company_id,
        exclude_conversation_id=conversation_id,
        limit=3,
    )
    if prior_history:
        history_lines = "\n\n".join(
            f"Past Ticket ({h.get('intent', 'General')} | Status: {h.get('conversation_status', 'completed')}):\n"
            f"Query: {(h.get('original_query') or {}).get('text', '')}\n"
            f"Summary: {h.get('summary', '')}"
            for h in prior_history
        )
        entries.append({
            "agent": "customer_history",
            "type": "cross_conversation_history",
            "message": (
                "Historical context from this customer's prior conversations:\n"
                + history_lines
            ),
        })

    return entries


def _save_request_diagnostics_safe(
    pool,
    *,
    conversation_id: str,
    request_id: str,
    company_id: str,
    state: dict,
) -> None:
    """
    Persist structured LangGraph diagnostics without failing the request on DB error.
    """
    try:
        save_request_diagnostics(
            pool=pool,
            conversation_id=conversation_id,
            request_id=request_id,
            company_id=company_id,
            state=state,
        )
    except Exception as exc:
        logger.warning("Diagnostics persistence failed for request %s: %s", request_id, exc)


def _save_request_precontext(
    pool,
    user_id: str,
    conversation_id: str,
    request_id: str,
    state: dict,
    status: str,
) -> None:
    """
    Generate and persist historical context for terminal requests.
    """

    if status not in ("completed", "escalated"):
        return

    try:
        data = precontext(
            user_id=user_id,
            conversation_id=conversation_id,
            request_id=request_id,
            state=state,
        )

        save_precontext(
            pool=pool,
            data=data,
        )

    except Exception as exc:
        # Precontext generation must not invalidate a successful
        # customer-facing workflow execution.
        print(f"Precontext generation failed: {exc}")
        traceback.print_exc()

def start_conversation(
    request: StartConversationRequest,
    pool,
    current_user: dict,
    *,
    image_bytes: bytes | None = None,
    image_content_type: str | None = None,
) -> ChatResponse:

    from customer_support.api.services.graph import api_graph

    user_id = current_user["id"]
    email = current_user.get("email")

    if not email:
        raise ValueError("Authenticated user email is missing.")

    query = (request.message or "").strip()

    if not query and image_bytes is None:
        raise ValueError("Customer message must contain text or an image.")

    user_metadata = current_user.get("user_metadata") or {}

    name = (
        user_metadata.get("full_name")
        or user_metadata.get("name")
        or "Customer"
    )

    company_id = getattr(request, "company_id", None) or "crackers"
    conversation_id = str(uuid4())
    company_info, company_prompts = _load_tenant_context(pool, company_id)

    register_conversation(
        pool=pool,
        conversation_id=conversation_id,
        user_id=user_id,
        company_id=company_id,
        customer_name=name,
        customer_email=email,
    )

    image_result = None

    if image_bytes is not None:
        image_result = process_uploaded_image(
            image_bytes=image_bytes,
            content_type=image_content_type,
            user_id=user_id,
            conversation_id=conversation_id,
            company_name=(company_info or {}).get("name"),
            custom_prompt=company_prompts.get("image"),
        )

    storage_path = (
        image_result["storage_path"]
        if image_result else None
    )

    image_analysis = (
        image_result["image_analysis"]
        if image_result else None
    )

    customer_message = HumanMessage(
        content=query,
        additional_kwargs={
            "storage_path": storage_path
        } if storage_path else {},
    )

    context = _build_precontext_entries(
        pool,
        user_id=user_id,
        company_id=company_id,
        conversation_id=None,
    )

    if query:
        context.append({
            "agent": "customer",
            "message": query,
        })

    if image_analysis:
        context.append({
            "agent": "image_analyser",
            "type": "image_analysis",
            "message": (
                "Analysis of the screenshot provided by the user:\n"
                + image_analysis
            ),
        })

    initial_state = {
        "name": name,
        "email": email,
        "messages": [customer_message],
        "customer_input": _build_customer_input(
            query,
            image_analysis,
        ),
        "original_customer_input": _build_customer_input(
            query,
            image_analysis,
        ),
        "artifacts": [],
        "context": context,
        "collected_information": {},
        "unavailable_information": [],
        "asked_questions": [],
        "customer_effort": "moderate",
        "company_id": company_id,
        "company_info": company_info,
        "company_prompts": company_prompts,
    }

    request_id = create_request(
        pool=pool,
        conversation_id=conversation_id,
        original_query=initial_state["original_customer_input"],
        idempotency_key=getattr(request, "idempotency_key", None),
        company_id=company_id,
    )

    try:
        result = api_graph.invoke(
            initial_state,
            config=_get_config(
                request_id,
                conversation_id=conversation_id,
                user_id=user_id,
                company_id=company_id,
            ),
        )
    except Exception:
        update_request(
            pool=pool,
            request_id=request_id,
            status="failed",
        )
        raise

    response = _build_chat_response(conversation_id, result)

    persistable_messages = _extract_persistable_messages(
        result.get("messages", [])
    )

    try:
        save_messages(
            pool=pool,
            conversation_id=conversation_id,
            request_id=request_id,
            messages=persistable_messages,
        )

        update_request(
            pool=pool,
            request_id=request_id,
            status=response.status,
            intent=result.get("intent"),
        )

        _save_request_diagnostics_safe(
            pool=pool,
            conversation_id=conversation_id,
            request_id=request_id,
            company_id=company_id,
            state=result,
        )

        _schedule_intelligence_projection_safe(
            pool=pool,
            conversation_id=conversation_id,
            request_id=request_id,
            company_id=company_id,
            user_id=user_id,
            state=result,
            status=response.status,
        )

        _save_request_precontext(
            pool=pool,
            user_id=user_id,
            conversation_id=conversation_id,
            request_id=request_id,
            state=result,
            status=response.status,
        )

        _save_conversation_metadata(
            pool=pool,
            conversation_id=conversation_id,
            response=response,
        )
    except Exception as exc:
        print(f"Failed to persist state for request {request_id}: {exc}")
        update_request(
            pool=pool,
            request_id=request_id,
            status="failed",
        )
        raise

    return response


def stream_start_conversation(
    request: StartConversationRequest,
    pool,
    current_user: dict,
    *,
    image_bytes: bytes | None = None,
    image_content_type: str | None = None,
):

    from customer_support.api.services.graph import api_graph

    user_id = current_user["id"]
    email = current_user.get("email")

    if not email:
        raise ValueError("Authenticated user email is missing.")

    query = (request.message or "").strip()
    print(
        f"[DEBUG] API input: query_length={len(query)}, "
        f"image_attached={image_bytes is not None}"
    )

    if not query and image_bytes is None:
        raise ValueError("Customer message must contain text or an image.")

    user_metadata = current_user.get("user_metadata") or {}

    name = (
        user_metadata.get("full_name")
        or user_metadata.get("name")
        or "Customer"
    )

    company_id = getattr(request, "company_id", None) or "crackers"
    conversation_id = str(uuid4())
    company_info, company_prompts = _load_tenant_context(pool, company_id)

    register_conversation(
        pool=pool,
        conversation_id=conversation_id,
        user_id=user_id,
        company_id=company_id,
        customer_name=name,
        customer_email=email,
    )

    image_result = None

    if image_bytes is not None:
        image_result = process_uploaded_image(
            image_bytes=image_bytes,
            content_type=image_content_type,
            user_id=user_id,
            conversation_id=conversation_id,
            company_name=(company_info or {}).get("name"),
            custom_prompt=company_prompts.get("image"),
        )

    storage_path = (
        image_result["storage_path"]
        if image_result else None
    )

    image_analysis = (
        image_result["image_analysis"]
        if image_result else None
    )

    customer_message = HumanMessage(
        content=query,
        additional_kwargs={
            "storage_path": storage_path
        } if storage_path else {},
    )

    context = _build_precontext_entries(
        pool,
        user_id=user_id,
        company_id=company_id,
        conversation_id=None,
    )

    if query:
        context.append({
            "agent": "customer",
            "message": query,
        })

    if image_analysis:
        context.append({
            "agent": "image_analyser",
            "type": "image_analysis",
            "message": (
                "Analysis of the screenshot provided by the user:\n"
                + image_analysis
            ),
        })

    initial_state = {
        "name": name,
        "email": email,
        "messages": [customer_message],
        "customer_input": _build_customer_input(
            query,
            image_analysis,
        ),
        "original_customer_input": _build_customer_input(
            query,
            image_analysis,
        ),
        "artifacts": [],
        "context": context,
        "collected_information": {},
        "unavailable_information": [],
        "asked_questions": [],
        "customer_effort": "moderate",
        "company_id": company_id,
        "company_info": company_info,
        "company_prompts": company_prompts,
    }

    request_id = create_request(
        pool=pool,
        conversation_id=conversation_id,
        original_query=initial_state["original_customer_input"],
        idempotency_key=getattr(request, "idempotency_key", None),
        company_id=company_id,
    )

    config = _get_config(
        request_id,
        conversation_id=conversation_id,
        user_id=user_id,
        company_id=company_id,
    )

    def event_generator():

        streamed_tokens = False

        yield _format_sse(
            "conversation_started",
            {"conversation_id": conversation_id},
        )

        try:
            for chunk in api_graph.stream(
                initial_state,
                config=config,
                stream_mode="custom",
                version="v2",
            ):

                if chunk.get("type") != "custom":
                    continue

                payload = chunk.get("data")

                if (
                    isinstance(payload, dict)
                    and payload.get("type") == "token"
                ):
                    streamed_tokens = True

                    yield _format_sse(
                        "token",
                        {
                            "content": payload.get("content", "")
                        },
                    )

            # Retrieve the final checkpoint after graph execution.
            snapshot = api_graph.get_state(config)

            result = dict(snapshot.values)

            interrupts = [
                interrupt
                for task in snapshot.tasks
                for interrupt in task.interrupts
            ]

            if interrupts:
                result["__interrupt__"] = interrupts

            response = _build_chat_response(
                conversation_id,
                result,
            )

            persistable_messages = _extract_persistable_messages(
                result.get("messages", [])
            )

            try:
                save_messages(
                    pool=pool,
                    conversation_id=conversation_id,
                    request_id=request_id,
                    messages=persistable_messages,
                )

                update_request(
                    pool=pool,
                    request_id=request_id,
                    status=response.status,
                    intent=result.get("intent"),
                )

                _save_request_diagnostics_safe(
                    pool=pool,
                    conversation_id=conversation_id,
                    request_id=request_id,
                    company_id=company_id,
                    state=result,
                )

                _schedule_intelligence_projection_safe(
                    pool=pool,
                    conversation_id=conversation_id,
                    request_id=request_id,
                    company_id=company_id,
                    user_id=user_id,
                    state=result,
                    status=response.status,
                )

                _save_request_precontext(
                    pool=pool,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    request_id=request_id,
                    state=result,
                    status=response.status,
                )

                _save_conversation_metadata(
                    pool=pool,
                    conversation_id=conversation_id,
                    response=response,
                )
            except Exception as persist_exc:
                print(f"Failed to persist state for streamed request {request_id}: {persist_exc}")
                update_request(pool=pool, request_id=request_id, status="failed")
                raise

            if response.requires_input:

                input_payload = {
                    "conversation_id": conversation_id,
                    "requires_input": True,
                    "input_metadata": response.input_metadata,
                }

                # Avoid sending the same response twice when it
                # has already been delivered through token events.
                if not streamed_tokens:
                    input_payload["message"] = response.message

                yield _format_sse(
                    "input_required",
                    input_payload,
                )

            yield _format_sse(
                "complete",
                {
                    "conversation_id": conversation_id,
                    "status": response.status,
                    "requires_input": response.requires_input,
                    **(
                        {"message": response.message}
                        if not streamed_tokens and not response.requires_input
                        and response.message
                        else {}
                    ),
                },
            )

        except GeneratorExit:
            # Client disconnected from SSE stream. Finalize state so request is not left abandoned.
            try:
                snapshot = api_graph.get_state(config)
                if snapshot and snapshot.values:
                    interrupts = [
                        interrupt
                        for task in getattr(snapshot, "tasks", [])
                        for interrupt in getattr(task, "interrupts", [])
                    ]
                    status = "awaiting_input" if interrupts else (snapshot.values.get("status") or "completed")
                    update_request(pool=pool, request_id=request_id, status=status)
                    _save_request_diagnostics_safe(
                        pool=pool,
                        conversation_id=conversation_id,
                        request_id=request_id,
                        company_id=company_id,
                        state=dict(snapshot.values),
                    )
                    _schedule_intelligence_projection_safe(
                        pool=pool,
                        conversation_id=conversation_id,
                        request_id=request_id,
                        company_id=company_id,
                        user_id=user_id,
                        state=dict(snapshot.values),
                        status=status,
                    )
                    _save_conversation_metadata(
                        pool=pool,
                        conversation_id=conversation_id,
                        response=ChatResponse(
                            conversation_id=conversation_id,
                            status=status,
                            message=None,
                            requires_input=(status == "awaiting_input"),
                        ),
                    )
                else:
                    update_request(pool=pool, request_id=request_id, status="failed")
            except Exception:
                try:
                    update_request(pool=pool, request_id=request_id, status="failed")
                except Exception:
                    pass
            raise

        except Exception as exc:
            try:
                update_request(pool=pool, request_id=request_id, status="failed")
            except Exception:
                pass
            # Log the full traceback for backend debugging.
            print(f"Error while streaming conversation: {exc}")
            traceback.print_exc()

            # Keep internal exception details hidden from customers.
            yield _format_sse(
                "error",
                {
                    "message": "An error occurred while processing your message."
                },
            )

    return event_generator()

def continue_conversation(
    request: ContinueConversationRequest,
    pool,
    *,
    user_id: str | None = None,
    current_user: dict | None = None,
    image_bytes: bytes | None = None,
    image_content_type: str | None = None,
) -> ChatResponse:

    from customer_support.api.services.graph import api_graph

    resolved_user_id, email, name = _resolve_user_info(current_user, user_id)
    conversation_id = request.conversation_id

    # 1. Verify conversation ownership.
    is_owner = verify_conversation_owner(
        pool=pool,
        conversation_id=conversation_id,
        user_id=resolved_user_id,
    )

    if not is_owner:
        raise ConversationNotFoundError("Conversation not found.")

    meta = get_conversation_metadata(pool, conversation_id, resolved_user_id)
    company_id = (meta.get("company_id") if meta else None) or "crackers"
    company_info, company_prompts = _load_tenant_context(pool, company_id)

    # 2. Prevent concurrent processing within the same conversation.
    reap_stale_processing_requests(pool, conversation_id)
    in_flight = get_processing_requests(pool, conversation_id)
    if in_flight:
        raise ValueError(
            "Another request in this conversation is currently being processed. "
            "Please wait a moment."
        )

    # 2b. Check idempotency if key provided
    if getattr(request, "idempotency_key", None):
        existing_req = get_request_by_idempotency_key(pool, conversation_id, request.idempotency_key)
        if existing_req:
            if existing_req["status"] == "processing":
                raise ValueError("Request with this idempotency key is currently being processed.")
            last_msg = get_last_assistant_message_for_request(pool, existing_req["request_id"])
            return ChatResponse(
                conversation_id=conversation_id,
                status=existing_req["status"],
                message=last_msg,
                requires_input=(existing_req["status"] == "awaiting_input"),
            )

    # 3. Validate customer input.
    query = (request.message or "").strip()

    if not query and image_bytes is None:
        raise ValueError("Customer message must contain text or an image.")

    # 4. Process optional attached image.
    image_result = None
    if image_bytes is not None:
        image_result = process_uploaded_image(
            image_bytes=image_bytes,
            content_type=image_content_type,
            user_id=resolved_user_id,
            conversation_id=conversation_id,
            company_name=(company_info or {}).get("name"),
            custom_prompt=company_prompts.get("image"),
        )

    storage_path = (
        image_result["storage_path"]
        if image_result
        else None
    )
    image_analysis = (
        image_result["image_analysis"]
        if image_result
        else None
    )

    # 5. Route the message to determine workflow disposition.
    routing = route_conversation_message(
        pool=pool,
        conversation_id=conversation_id,
        message=query,
        image_analysis=image_analysis,
    )

    # Branch A: Clarification required (ambiguous between multiple pending requests)
    if routing.decision == RouterDecision.CLARIFY_ROUTING:
        clarification_msg = routing.clarification_message or (
            "Could you please clarify which of your open requests you are referring to?"
        )

        user_persistable = {
            "role": "user",
            "content": query,
            "storage_path": storage_path,
        }
        asst_persistable = {
            "role": "assistant",
            "content": clarification_msg,
            "storage_path": None,
        }
        save_messages(
            pool=pool,
            conversation_id=conversation_id,
            request_id=None,
            messages=[user_persistable, asst_persistable],
        )

        response = ChatResponse(
            conversation_id=conversation_id,
            status="awaiting_input",
            message=clarification_msg,
            requires_input=True,
            input_metadata={"type": "routing_clarification"},
        )

        _save_conversation_metadata(
            pool=pool,
            conversation_id=conversation_id,
            response=response,
        )

        return response

    # Branch B: Start a new independent request within this conversation
    if routing.decision == RouterDecision.NEW_REQUEST:
        context = _build_precontext_entries(
            pool,
            user_id=resolved_user_id,
            company_id=company_id,
            conversation_id=conversation_id,
        )

        customer_message = HumanMessage(
            content=query,
            additional_kwargs={
                "storage_path": storage_path
            } if storage_path else {},
        )

        if query:
            context.append({
                "agent": "customer",
                "message": query,
            })

        if image_analysis:
            context.append({
                "agent": "image_analyser",
                "type": "image_analysis",
                "message": (
                    "Analysis of the screenshot provided by the user:\n"
                    + image_analysis
                ),
            })

        initial_state = {
            "name": name,
            "email": email,
            "messages": [customer_message],
            "customer_input": _build_customer_input(
                query,
                image_analysis,
            ),
            "original_customer_input": _build_customer_input(
                query,
                image_analysis,
            ),
            "artifacts": [],
            "context": context,
            "collected_information": {},
            "unavailable_information": [],
            "asked_questions": [],
            "customer_effort": "moderate",
            "company_id": company_id,
            "company_info": company_info,
            "company_prompts": company_prompts,
        }

        new_request_id = create_request(
            pool=pool,
            conversation_id=conversation_id,
            original_query=initial_state["original_customer_input"],
            idempotency_key=getattr(request, "idempotency_key", None),
            company_id=company_id,
        )

        try:
            result = api_graph.invoke(
                initial_state,
                config=_get_config(
                    new_request_id,
                    conversation_id=conversation_id,
                    user_id=resolved_user_id,
                    company_id=company_id,
                ),
            )
        except Exception:
            update_request(
                pool=pool,
                request_id=new_request_id,
                status="failed",
            )
            raise

        response = _build_chat_response(conversation_id, result)

        persistable_messages = _extract_persistable_messages(
            result.get("messages", [])
        )

        try:
            save_messages(
                pool=pool,
                conversation_id=conversation_id,
                request_id=new_request_id,
                messages=persistable_messages,
            )

            update_request(
                pool=pool,
                request_id=new_request_id,
                status=response.status,
                intent=result.get("intent"),
            )

            _save_request_diagnostics_safe(
                pool=pool,
                conversation_id=conversation_id,
                request_id=new_request_id,
                company_id=company_id,
                state=result,
            )

            _schedule_intelligence_projection_safe(
                pool=pool,
                conversation_id=conversation_id,
                request_id=new_request_id,
                company_id=company_id,
                user_id=resolved_user_id,
                state=result,
                status=response.status,
            )

            _save_request_precontext(
                pool=pool,
                user_id=resolved_user_id,
                conversation_id=conversation_id,
                request_id=new_request_id,
                state=result,
                status=response.status,
            )

            _save_conversation_metadata(
                pool=pool,
                conversation_id=conversation_id,
                response=response,
            )
        except Exception as persist_exc:
            print(f"Failed to persist state for new request {new_request_id}: {persist_exc}")
            update_request(pool=pool, request_id=new_request_id, status="failed")
            raise

        return response

    # Branch C: Continue an existing pending request
    target_request_id = routing.target_request_id
    config = _get_config(
        target_request_id,
        conversation_id=conversation_id,
        user_id=resolved_user_id,
        company_id=company_id,
    )

    state = api_graph.get_state(config)

    if not state.values:
        raise ConversationNotFoundError(
            f"State for request {target_request_id} not found."
        )

    if not state.tasks or not any(
        task.interrupts for task in state.tasks
    ):
        raise ValueError(
            f"Request {target_request_id} is not waiting for customer input."
        )

    prior_message_count = len(state.values.get("messages", []))

    update_request(
        pool=pool,
        request_id=target_request_id,
        status="processing",
    )

    customer_input = {
        "message": query,
        "company_id": company_id,
        "company_info": company_info,
        "company_prompts": company_prompts,
    }

    if image_result:
        customer_input["storage_path"] = image_result["storage_path"]
        customer_input["image_analysis"] = image_result["image_analysis"]

    try:
        result = api_graph.invoke(
            Command(resume=customer_input),
            config=config,
        )
    except Exception:
        update_request(
            pool=pool,
            request_id=target_request_id,
            status="failed",
        )
        raise

    response = _build_chat_response(
        conversation_id,
        result,
    )

    new_messages = result.get("messages", [])[prior_message_count:]
    persistable_messages = _extract_persistable_messages(new_messages)
    if storage_path:
        for m in persistable_messages:
            if m["role"] == "user" and not m.get("storage_path"):
                m["storage_path"] = storage_path
                break

    try:
        save_messages(
            pool=pool,
            conversation_id=conversation_id,
            request_id=target_request_id,
            messages=persistable_messages,
        )

        update_request(
            pool=pool,
            request_id=target_request_id,
            status=response.status,
            intent=result.get("intent"),
        )

        _save_request_diagnostics_safe(
            pool=pool,
            conversation_id=conversation_id,
            request_id=target_request_id,
            company_id=company_id,
            state=result,
        )

        _schedule_intelligence_projection_safe(
            pool=pool,
            conversation_id=conversation_id,
            request_id=target_request_id,
            company_id=company_id,
            user_id=resolved_user_id,
            state=result,
            status=response.status,
        )

        _save_request_precontext(
            pool=pool,
            user_id=resolved_user_id,
            conversation_id=conversation_id,
            request_id=target_request_id,
            state=result,
            status=response.status,
        )

        _save_conversation_metadata(
            pool=pool,
            conversation_id=conversation_id,
            response=response,
        )
    except Exception as persist_exc:
        print(f"Failed to persist state for resumed request {target_request_id}: {persist_exc}")
        update_request(pool=pool, request_id=target_request_id, status="failed")
        raise

    return response


def stream_continue_conversation(
    request: ContinueConversationRequest,
    pool,
    *,
    user_id: str | None = None,
    current_user: dict | None = None,
    image_bytes: bytes | None = None,
    image_content_type: str | None = None,
):

    from customer_support.api.services.graph import api_graph

    resolved_user_id, email, name = _resolve_user_info(current_user, user_id)
    conversation_id = request.conversation_id

    # 1. Verify conversation ownership.
    is_owner = verify_conversation_owner(
        pool=pool,
        conversation_id=conversation_id,
        user_id=resolved_user_id,
    )

    if not is_owner:
        raise ConversationNotFoundError("Conversation not found.")

    meta = get_conversation_metadata(pool, conversation_id, resolved_user_id)
    company_id = (meta.get("company_id") if meta else None) or "crackers"
    company_info, company_prompts = _load_tenant_context(pool, company_id)

    # 2. Prevent concurrent processing within the same conversation.
    reap_stale_processing_requests(pool, conversation_id)
    in_flight = get_processing_requests(pool, conversation_id)
    if in_flight:
        raise ValueError(
            "Another request in this conversation is currently being processed. "
            "Please wait a moment."
        )

    # 2b. Check idempotency if key provided
    if getattr(request, "idempotency_key", None):
        existing_req = get_request_by_idempotency_key(pool, conversation_id, request.idempotency_key)
        if existing_req:
            if existing_req["status"] == "processing":
                raise ValueError("Request with this idempotency key is currently being processed.")
            last_msg = get_last_assistant_message_for_request(pool, existing_req["request_id"])

            def cached_event_generator():
                yield _format_sse("conversation_resumed", {"conversation_id": conversation_id})
                if last_msg:
                    yield _format_sse("token", {"content": last_msg})
                if existing_req["status"] == "awaiting_input":
                    yield _format_sse("input_required", {"conversation_id": conversation_id, "requires_input": True})
                yield _format_sse("complete", {
                    "conversation_id": conversation_id,
                    "status": existing_req["status"],
                    "requires_input": (existing_req["status"] == "awaiting_input"),
                    **({"message": last_msg} if last_msg else {}),
                })
            return cached_event_generator()

    # 3. Validate customer input.
    query = (request.message or "").strip()

    if not query and image_bytes is None:
        raise ValueError(
            "Customer message must contain text or an image."
        )

    # 4. Process optional attached image.
    image_result = None

    if image_bytes is not None:
        image_result = process_uploaded_image(
            image_bytes=image_bytes,
            content_type=image_content_type,
            user_id=resolved_user_id,
            conversation_id=conversation_id,
            company_name=(company_info or {}).get("name"),
            custom_prompt=company_prompts.get("image"),
        )

    storage_path = (
        image_result["storage_path"]
        if image_result
        else None
    )
    image_analysis = (
        image_result["image_analysis"]
        if image_result
        else None
    )

    # 5. Route the message before starting the stream.
    routing = route_conversation_message(
        pool=pool,
        conversation_id=conversation_id,
        message=query,
        image_analysis=image_analysis,
    )

    # 6. Stream the response based on the routing decision.
    def event_generator():

        streamed_tokens = False

        yield _format_sse(
            "conversation_resumed",
            {"conversation_id": conversation_id},
        )

        active_request_id = None

        try:
            # Branch A: Clarification prompt
            if routing.decision == RouterDecision.CLARIFY_ROUTING:
                clarification_msg = routing.clarification_message or (
                    "Could you please clarify which of your open requests you are referring to?"
                )

                user_persistable = {
                    "role": "user",
                    "content": query,
                    "storage_path": storage_path,
                }
                asst_persistable = {
                    "role": "assistant",
                    "content": clarification_msg,
                    "storage_path": None,
                }
                save_messages(
                    pool=pool,
                    conversation_id=conversation_id,
                    request_id=None,
                    messages=[user_persistable, asst_persistable],
                )

                response = ChatResponse(
                    conversation_id=conversation_id,
                    status="awaiting_input",
                    message=clarification_msg,
                    requires_input=True,
                    input_metadata={"type": "routing_clarification"},
                )

                _save_conversation_metadata(
                    pool=pool,
                    conversation_id=conversation_id,
                    response=response,
                )

                yield _format_sse(
                    "token",
                    {"content": clarification_msg},
                )

                yield _format_sse(
                    "input_required",
                    {
                        "conversation_id": conversation_id,
                        "requires_input": True,
                        "input_metadata": response.input_metadata,
                    },
                )

                yield _format_sse(
                    "complete",
                    {
                        "conversation_id": conversation_id,
                        "status": "awaiting_input",
                        "requires_input": True,
                    },
                )
                return

            # Branch B: Stream a brand-new independent request
            if routing.decision == RouterDecision.NEW_REQUEST:
                context = _build_precontext_entries(
                    pool,
                    user_id=resolved_user_id,
                    company_id=company_id,
                    conversation_id=conversation_id,
                )

                customer_message = HumanMessage(
                    content=query,
                    additional_kwargs={
                        "storage_path": storage_path
                    } if storage_path else {},
                )

                if query:
                    context.append({
                        "agent": "customer",
                        "message": query,
                    })

                if image_analysis:
                    context.append({
                        "agent": "image_analyser",
                        "type": "image_analysis",
                        "message": (
                            "Analysis of the screenshot provided by the user:\n"
                            + image_analysis
                        ),
                    })

                initial_state = {
                    "name": name,
                    "email": email,
                    "messages": [customer_message],
                    "customer_input": _build_customer_input(
                        query,
                        image_analysis,
                    ),
                    "original_customer_input": _build_customer_input(
                        query,
                        image_analysis,
                    ),
                    "artifacts": [],
                    "context": context,
                    "collected_information": {},
                    "unavailable_information": [],
                    "asked_questions": [],
                    "customer_effort": "moderate",
                    "company_id": company_id,
                    "company_info": company_info,
                    "company_prompts": company_prompts,
                }

                new_request_id = create_request(
                    pool=pool,
                    conversation_id=conversation_id,
                    original_query=initial_state["original_customer_input"],
                    idempotency_key=getattr(request, "idempotency_key", None),
                    company_id=company_id,
                )
                active_request_id = new_request_id
                config = _get_config(
                    new_request_id,
                    conversation_id=conversation_id,
                    user_id=resolved_user_id,
                    company_id=company_id,
                )

                for chunk in api_graph.stream(
                    initial_state,
                    config=config,
                    stream_mode="custom",
                    version="v2",
                ):
                    if chunk.get("type") != "custom":
                        continue

                    payload = chunk.get("data")
                    if (
                        isinstance(payload, dict)
                        and payload.get("type") == "token"
                    ):
                        streamed_tokens = True
                        yield _format_sse(
                            "token",
                            {"content": payload.get("content", "")},
                        )

                snapshot = api_graph.get_state(config)
                result = dict(snapshot.values)

                interrupts = [
                    interrupt
                    for task in snapshot.tasks
                    for interrupt in task.interrupts
                ]
                if interrupts:
                    result["__interrupt__"] = interrupts

                response = _build_chat_response(conversation_id, result)

                persistable_messages = _extract_persistable_messages(
                    result.get("messages", [])
                )
                if storage_path:
                    for m in persistable_messages:
                        if m["role"] == "user" and not m.get("storage_path"):
                            m["storage_path"] = storage_path
                            break

                try:
                    save_messages(
                        pool=pool,
                        conversation_id=conversation_id,
                        request_id=new_request_id,
                        messages=persistable_messages,
                    )

                    update_request(
                        pool=pool,
                        request_id=new_request_id,
                        status=response.status,
                        intent=result.get("intent"),
                    )

                    _save_request_diagnostics_safe(
                        pool=pool,
                        conversation_id=conversation_id,
                        request_id=new_request_id,
                        company_id=company_id,
                        state=result,
                    )

                    _schedule_intelligence_projection_safe(
                        pool=pool,
                        conversation_id=conversation_id,
                        request_id=new_request_id,
                        company_id=company_id,
                        user_id=resolved_user_id,
                        state=result,
                        status=response.status,
                    )

                    _save_request_precontext(
                        pool=pool,
                        user_id=resolved_user_id,
                        conversation_id=conversation_id,
                        request_id=new_request_id,
                        state=result,
                        status=response.status,
                    )

                    _save_conversation_metadata(
                        pool=pool,
                        conversation_id=conversation_id,
                        response=response,
                    )
                except Exception as persist_exc:
                    print(f"Failed to persist state for new stream request {new_request_id}: {persist_exc}")
                    update_request(pool=pool, request_id=new_request_id, status="failed")
                    raise

                if response.requires_input:
                    input_payload = {
                        "conversation_id": conversation_id,
                        "requires_input": True,
                        "input_metadata": response.input_metadata,
                    }
                    if not streamed_tokens:
                        input_payload["message"] = response.message

                    yield _format_sse("input_required", input_payload)

                yield _format_sse(
                    "complete",
                    {
                        "conversation_id": conversation_id,
                        "status": response.status,
                        "requires_input": response.requires_input,
                        **(
                            {"message": response.message}
                            if not streamed_tokens
                            and not response.requires_input
                            and response.message
                            else {}
                        ),
                    },
                )
                return

            # Branch C: Stream resuming an existing pending request
            target_request_id = routing.target_request_id
            active_request_id = target_request_id
            config = _get_config(
                target_request_id,
                conversation_id=conversation_id,
                user_id=resolved_user_id,
                company_id=company_id,
            )

            state = api_graph.get_state(config)
            if not state.values:
                raise ConversationNotFoundError(
                    f"State for request {target_request_id} not found."
                )

            if not state.tasks or not any(
                task.interrupts for task in state.tasks
            ):
                raise ValueError(
                    f"Request {target_request_id} is not waiting for customer input."
                )

            prior_message_count = len(state.values.get("messages", []))

            update_request(
                pool=pool,
                request_id=target_request_id,
                status="processing",
            )

            customer_input = {
                "message": query,
                "company_id": company_id,
                "company_info": company_info,
                "company_prompts": company_prompts,
            }
            if image_result:
                customer_input["storage_path"] = image_result["storage_path"]
                customer_input["image_analysis"] = image_result["image_analysis"]

            for chunk in api_graph.stream(
                Command(resume=customer_input),
                config=config,
                stream_mode="custom",
                version="v2",
            ):
                if chunk.get("type") != "custom":
                    continue

                payload = chunk.get("data")
                if (
                    isinstance(payload, dict)
                    and payload.get("type") == "token"
                ):
                    streamed_tokens = True
                    yield _format_sse(
                        "token",
                        {"content": payload.get("content", "")},
                    )

            snapshot = api_graph.get_state(config)
            result = dict(snapshot.values)

            interrupts = [
                interrupt
                for task in snapshot.tasks
                for interrupt in task.interrupts
            ]
            if interrupts:
                result["__interrupt__"] = interrupts

            response = _build_chat_response(
                conversation_id,
                result,
            )

            new_messages = result.get("messages", [])[prior_message_count:]
            persistable_messages = _extract_persistable_messages(new_messages)
            if storage_path:
                for m in persistable_messages:
                    if m["role"] == "user" and not m.get("storage_path"):
                        m["storage_path"] = storage_path
                        break

            try:
                save_messages(
                    pool=pool,
                    conversation_id=conversation_id,
                    request_id=target_request_id,
                    messages=persistable_messages,
                )

                update_request(
                    pool=pool,
                    request_id=target_request_id,
                    status=response.status,
                    intent=result.get("intent"),
                )

                _save_request_diagnostics_safe(
                    pool=pool,
                    conversation_id=conversation_id,
                    request_id=target_request_id,
                    company_id=company_id,
                    state=result,
                )

                _schedule_intelligence_projection_safe(
                    pool=pool,
                    conversation_id=conversation_id,
                    request_id=target_request_id,
                    company_id=company_id,
                    user_id=resolved_user_id,
                    state=result,
                    status=response.status,
                )

                _save_request_precontext(
                    pool=pool,
                    user_id=resolved_user_id,
                    conversation_id=conversation_id,
                    request_id=target_request_id,
                    state=result,
                    status=response.status,
                )

                _save_conversation_metadata(
                    pool=pool,
                    conversation_id=conversation_id,
                    response=response,
                )
            except Exception as persist_exc:
                print(f"Failed to persist state for resumed stream request {target_request_id}: {persist_exc}")
                update_request(pool=pool, request_id=target_request_id, status="failed")
                raise

            if response.requires_input:
                input_payload = {
                    "conversation_id": conversation_id,
                    "requires_input": True,
                    "input_metadata": response.input_metadata,
                }
                if not streamed_tokens:
                    input_payload["message"] = response.message

                yield _format_sse("input_required", input_payload)

            yield _format_sse(
                "complete",
                {
                    "conversation_id": conversation_id,
                    "status": response.status,
                    "requires_input": response.requires_input,
                    **(
                        {"message": response.message}
                        if not streamed_tokens
                        and not response.requires_input
                        and response.message
                        else {}
                    ),
                },
            )

        except GeneratorExit:
            # Client disconnected from SSE stream. Finalize state so request is not left abandoned.
            if active_request_id:
                try:
                    snapshot = api_graph.get_state(
                        _get_config(
                            active_request_id,
                            conversation_id=conversation_id,
                            user_id=resolved_user_id,
                            company_id=company_id,
                        )
                    )
                    if snapshot and snapshot.values:
                        interrupts = [
                            interrupt
                            for task in getattr(snapshot, "tasks", [])
                            for interrupt in getattr(task, "interrupts", [])
                        ]
                        status = "awaiting_input" if interrupts else (snapshot.values.get("status") or "completed")
                        update_request(pool=pool, request_id=active_request_id, status=status)
                        _save_request_diagnostics_safe(
                            pool=pool,
                            conversation_id=conversation_id,
                            request_id=active_request_id,
                            company_id=company_id,
                            state=dict(snapshot.values),
                        )
                        _schedule_intelligence_projection_safe(
                            pool=pool,
                            conversation_id=conversation_id,
                            request_id=active_request_id,
                            company_id=company_id,
                            user_id=resolved_user_id,
                            state=dict(snapshot.values),
                            status=status,
                        )
                        _save_conversation_metadata(
                            pool=pool,
                            conversation_id=conversation_id,
                            response=ChatResponse(
                                conversation_id=conversation_id,
                                status=status,
                                message=None,
                                requires_input=(status == "awaiting_input"),
                            ),
                        )
                    else:
                        update_request(pool=pool, request_id=active_request_id, status="failed")
                except Exception:
                    try:
                        update_request(pool=pool, request_id=active_request_id, status="failed")
                    except Exception:
                        pass
            raise

        except Exception as exc:
            if active_request_id:
                try:
                    update_request(
                        pool=pool,
                        request_id=active_request_id,
                        status="failed",
                    )
                except Exception:
                    pass

            print(f"Error while streaming conversation continuation: {exc}")
            traceback.print_exc()

            yield _format_sse(
                "error",
                {
                    "message": "An error occurred while processing your message."
                },
            )

    return event_generator()


class ConversationNotFoundError(Exception):
    pass


def get_conversation_detail(
    conversation_id: str,
    pool,
    user_id: str,
) -> ConversationDetailResponse:

    # 1. Retrieve metadata only if the authenticated user owns the conversation.
    metadata = get_conversation_metadata(
        pool=pool,
        conversation_id=conversation_id,
        user_id=user_id,
    )

    if not metadata:
        raise ConversationNotFoundError("Conversation not found.")

    # 2. Retrieve the complete chronological transcript from the database.
    db_messages = get_conversation_messages(pool, conversation_id)

    messages = []
    for msg in db_messages:
        role = msg["role"]
        content = msg["content"] or ""
        storage_path = msg.get("storage_path")

        image_url = None
        if storage_path:
            try:
                image_url = create_image_signed_url(storage_path)
            except Exception as exc:
                print(
                    f"Failed to generate signed URL for storage path {storage_path}: {exc}"
                )

        messages.append(
            ConversationMessage(
                role=role,
                content=content,
                image_url=image_url,
            )
        )

    return ConversationDetailResponse(
        conversation_id=metadata["conversation_id"],
        status=metadata["status"],
        created_at=metadata["created_at"],
        updated_at=metadata["updated_at"],
        messages=messages,
    )


_active_graph_pool = None


def set_graph_pool(graph_pool) -> None:
    global _active_graph_pool
    _active_graph_pool = graph_pool


def get_graph_pool():
    return _active_graph_pool


def _schedule_intelligence_projection_safe(
    *,
    pool,
    conversation_id: str,
    request_id: str,
    company_id: str,
    user_id: str | None,
    state: dict | None,
    status: str | None,
) -> None:
    graph_pool = _active_graph_pool
    if graph_pool is None:
        return
    try:
        from customer_support.api.services.intelligence_extractor import (
            schedule_intelligence_projection,
        )

        schedule_intelligence_projection(
            pool,
            graph_pool,
            request_id=request_id,
            conversation_id=conversation_id,
            company_id=company_id or "crackers",
            user_id=user_id,
            state=state,
            status=status,
        )
    except Exception as exc:
        print(
            f"Warning: failed to schedule support intelligence projection for {request_id}: {exc}"
        )