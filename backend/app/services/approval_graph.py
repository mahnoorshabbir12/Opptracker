"""LangGraph coordinator with interrupt()-based approval pause and resume."""

from contextlib import contextmanager
from typing import Any, TypedDict
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.config import get_settings


def build_pg_checkpointer_uri(database_url: str) -> str:
    """Convert SQLAlchemy URL to libpq URI with TCP keepalives for Neon SSL stability."""
    pg_uri = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    parsed = urlparse(pg_uri)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params.setdefault("keepalives", "1")
    params.setdefault("keepalives_idle", "30")
    params.setdefault("keepalives_interval", "10")
    params.setdefault("keepalives_count", "5")
    return urlunparse(parsed._replace(query=urlencode(params)))


class ApprovalState(TypedDict, total=False):
    user_id: str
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
_PG_SETUP_DONE = False


@contextmanager
def _open_checkpointer(explicit_checkpointer=None):
    """Yield an active BaseCheckpointSaver.

    In `langgraph-checkpoint-postgres` 3.x, `PostgresSaver.from_conn_string()` is a
    context manager that must be entered before compiling/invoking the graph.
    """
    global _PG_SETUP_DONE
    if explicit_checkpointer is not None:
        yield explicit_checkpointer
        return

    settings = get_settings()
    url = settings.normalized_database_url
    if url.startswith("postgresql"):
        try:
            from langgraph.checkpoint.postgres import PostgresSaver
        except ImportError:
            yield _MEMORY_CHECKPOINTER
            return

        pg_uri = build_pg_checkpointer_uri(url)
        with PostgresSaver.from_conn_string(pg_uri) as saver:
            if not _PG_SETUP_DONE:
                saver.setup()
                _PG_SETUP_DONE = True
            yield saver
        return

    yield _MEMORY_CHECKPOINTER


def build_approval_graph(checkpointer=None):
    builder = StateGraph(ApprovalState)
    builder.add_node("prepare_action", _prepare_action_node)
    builder.add_node("approval", _approval_interrupt_node)
    builder.add_edge(START, "prepare_action")
    builder.add_edge("prepare_action", "approval")
    builder.add_edge("approval", END)
    return builder.compile(checkpointer=checkpointer or _MEMORY_CHECKPOINTER)


def _assert_thread_owner(user_id: str, thread_id: str) -> None:
    """LangGraph checkpoints are keyed by thread_id; enforce a user namespace on every call."""
    if not thread_id.startswith(f"user-{user_id}:"):
        raise PermissionError("LangGraph thread does not belong to this user.")


def start_approval_thread(
    *,
    user_id: str,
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
    _assert_thread_owner(user_id, thread_id)
    config = {"configurable": {"thread_id": thread_id}}
    with _open_checkpointer(checkpointer) as saver:
        graph = build_approval_graph(checkpointer=saver)
        return graph.invoke(
            {
                "user_id": user_id,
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
    user_id: str,
    thread_id: str,
    decision: str,
    note: str | None = None,
    proposed_events: list[dict[str, Any]] | None = None,
    checkpointer=None,
) -> dict[str, Any]:
    _assert_thread_owner(user_id, thread_id)
    config = {"configurable": {"thread_id": thread_id}}
    payload: dict[str, Any] = {"decision": decision}
    if note is not None:
        payload["note"] = note
    if proposed_events is not None:
        payload["proposed_events"] = proposed_events
    with _open_checkpointer(checkpointer) as saver:
        graph = build_approval_graph(checkpointer=saver)
        return graph.invoke(Command(resume=payload), config=config)
