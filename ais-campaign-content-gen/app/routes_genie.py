"""Genie Agent routes: ask the campaign data a question in plain language. Routes follow docs/CONTRACT_V2.md."""
from __future__ import annotations

import os
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()

MAX_ROWS = 50
ASK_TIMEOUT = timedelta(minutes=5)


class AskRequest(BaseModel):
    question: str
    conversation_id: str | None = None


def configured_space_id() -> str | None:
    """GENIE_SPACE_ID, or None when it is empty or `none` (the bundle default, since an app env value cannot be empty)."""
    space_id = os.getenv("GENIE_SPACE_ID", "").strip()
    return None if space_id.lower() in ("", "none") else space_id


def _space_id() -> str:
    space_id = configured_space_id()
    if not space_id:
        raise HTTPException(503, "GENIE_SPACE_ID is not set; run scripts/setup_genie.py and set var genie_space_id")
    return space_id


def _client():
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient()


def space_url(host: str, space_id: str) -> str:
    host = host if host.startswith("http") else f"https://{host}"
    return f"{host.rstrip('/')}/genie/rooms/{space_id}"


def ask(w, space_id: str, question: str, conversation_id: str | None = None) -> dict[str, Any]:
    """One Genie turn: the answer text, the SQL Genie ran, and the first MAX_ROWS rows of its result."""
    if conversation_id:
        msg = w.genie.create_message_and_wait(space_id, conversation_id, question, timeout=ASK_TIMEOUT)
    else:
        msg = w.genie.start_conversation_and_wait(space_id, question, timeout=ASK_TIMEOUT)
    status = getattr(msg.status, "value", msg.status)
    if status != "COMPLETED":
        detail = msg.error.error if msg.error else status
        raise RuntimeError(f"Genie message {msg.message_id} ended {status}: {detail}")

    texts, sql, columns, rows = [], None, [], []
    for att in msg.attachments or []:
        if att.text and att.text.content:
            texts.append(att.text.content)
        if att.query and sql is None:
            sql = att.query.query
            if att.query.description:
                texts.append(att.query.description)
            result = w.genie.get_message_attachment_query_result(
                space_id, msg.conversation_id, msg.message_id, att.attachment_id).statement_response
            if result and result.manifest and result.manifest.schema:
                columns = [c.name for c in result.manifest.schema.columns or []]
            if result and result.result:
                rows = (result.result.data_array or [])[:MAX_ROWS]
    return {"answer_text": "\n\n".join(texts), "sql": sql, "columns": columns, "rows": rows,
            "conversation_id": msg.conversation_id}


@router.post("/api/genie/ask")
def genie_ask(req: AskRequest):
    import app as main

    question = req.question.strip()
    if not question:
        raise HTTPException(422, "question is empty")
    space_id = _space_id()

    def work(progress):
        progress("asking Genie")
        return ask(_client(), space_id, question, req.conversation_id)

    return {"run_id": main.registry.submit("genie_ask", None, work, target=question[:120])}


@router.get("/api/genie/space")
def genie_space():
    space_id = _space_id()
    return {"space_id": space_id, "url": space_url(_client().config.host, space_id)}
