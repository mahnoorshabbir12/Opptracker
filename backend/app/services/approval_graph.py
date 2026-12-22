"""LangGraph coordinator with interrupt()-based approval pause and resume."""

from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.config import get_settings


class ApprovalState(TypedDict, total=False):
    action_id: str
    opportunity_id: str
    title: str
    url: str
    deadline: str
    proposed_events: list[dict[str, Any]]
    note: str
    decision: str
    approved: bool


def _prepare_action_node(state: ApprovalState) -> dict[str, Any]:
    # Proposed events and note are prepared prior to pausing for human review.
    return {
        "proposed_events": list(state.get("proposed_events") or []),
        "note": state.get("note") or "",
    }


def _approval_interrupt_node(state: ApprovalState) -> dict[str, Any]:
    """Pause execution until the student approves, edits, or rejects."""
    resume_payload = interrupt(
        {
            "action_id": state["action_id"],
            "title": state["title"],
            "proposed_events": state["proposed_events"],
            "note": state["note"],
        }
    )
    decision = str(resume_payload.get("decision", "reject"))
    updated_note = resume_payload.get("note", state["note"])
    updated_events = resume_payload.get("proposed_events", state["proposed_events"])
    return {
        "decision": decision,
        "approved": decision in {"approve", "edit"},
        "note": updated_note,
        "proposed_events": updated_events,
    }


_MEMORY_CHECKPOINTER = InMemorySaver()


def _get_checkpointer():
    settings = get_settings()
    url = settings.normalized_database_url
    if url.startswith("postgresql"):
        try:
            from langgraph.checkpoint.postgres import PostgresSaver

            # Normalize back to plain libpq URI for psycopg
            pg_uri = url.replace("postgresql+psycopg://", "postgresql://", 1)
            saver = PostgresSaver.from_conn_string(pg_uri)
            return saver
        except ImportError:
            return _MEMORY_CHECKPOINTER
    return _MEMORY_CHECKPOINTER


def build_approval_graph(checkpointer=None):
    builder = StateGraph(ApprovalState)
    builder.add_node("prepare_action", _prepare_action_node)
    builder.add_node("approval", _approval_interrupt_node)
    builder.add_edge(START, "prepare_action")
    builder.add_edge("prepare_action", "approval")
    builder.add_edge("approval", END)
    return builder.compile(checkpointer=checkpointer or _get_checkpointer())


def start_approval_thread(
    *,
    thread_id: str,
    action_id: str,
    opportunity_id: str,
    title: str,
    url: str,
    deadline: str,
    proposed_events: list[dict[str, Any]],
    note: str,
    checkpointer=None,
) -> dict[str, Any]:
    graph = build_approval_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id}}
    return graph.invoke(
        {
            "action_id": action_id,
            "opportunity_id": opportunity_id,
            "title": title,
            "url": url,
            "deadline": deadline,
            "proposed_events": proposed_events,
            "note": note,
        },
        config=config,
    )


def resume_approval_thread(
    *,
    thread_id: str,
    decision: str,
    note: str | None = None,
    proposed_events: list[dict[str, Any]] | None = None,
    checkpointer=None,
) -> dict[str, Any]:
    graph = build_approval_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id}}
    payload: dict[str, Any] = {"decision": decision}
    if note is not None:
        payload["note"] = note
    if proposed_events is not None:
        payload["proposed_events"] = proposed_events
    return graph.invoke(Command(resume=payload), config=config)
