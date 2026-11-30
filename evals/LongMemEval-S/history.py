"""Expose one case history as two read-only MCP tools."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import socket
import sqlite3
from threading import Thread
from time import monotonic, sleep

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel
import uvicorn

from .data import HistorySession

SEARCH_DESCRIPTION = (
    "Search the user's prior conversations by keyword. Results include dates, matching message excerpts "
    "and session IDs. Use focused terms; try another query or read the session when evidence is incomplete."
)
READ_DESCRIPTION = "Read the complete dated conversation for a session ID returned by search."
COMMON_WORDS = frozenset("a an and are about at did do for from i in is it me my of on or the to was were what when where which who with you your".split())


class SearchHit(BaseModel):
    session_id: str
    date: str
    role: str
    excerpt: str


class HistorySearch:
    def __init__(self, path: Path, sessions: tuple[HistorySession, ...], log: Path) -> None:
        self.path = path
        self.sessions = {session.session_id: session for session in sessions}
        self.log = log
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE VIRTUAL TABLE messages USING fts5(session_id UNINDEXED, role UNINDEXED, content,"
                       " tokenize='porter unicode61')")
            db.executemany(
                "INSERT INTO messages VALUES (?, ?, ?)",
                ((session.session_id, message.role, message.content)
                 for session in sessions for message in session.messages),
            )

    def search(self, query: str) -> list[SearchHit]:
        terms = tuple(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold())))[:32]
        keywords = tuple(term for term in terms if term not in COMMON_WORDS) or terms
        rows = []
        if keywords:
            expression = " OR ".join(f'"{term}"' for term in keywords)
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
                rows = db.execute(
                    "SELECT session_id, role, snippet(messages, 2, '', '', ' … ', 48)"
                    " FROM messages WHERE messages MATCH ? ORDER BY rank, rowid",
                    (expression,),
                ).fetchall()
        hits: dict[str, SearchHit] = {}
        for session_id, role, excerpt in rows:
            if session_id not in hits:
                hits[session_id] = SearchHit(session_id=session_id, date=self.sessions[session_id].date,
                                             role=role, excerpt=excerpt)
                if len(hits) == 5:
                    break
        self.record("search", query=query, docids=list(hits))
        return list(hits.values())

    def get_document(self, docid: str) -> HistorySession:
        session = self.sessions.get(docid)
        self.record("get_document", docid=docid, found=session is not None)
        if session is None:
            raise ValueError("Unknown session ID for this history")
        return session

    def record(self, tool: str, **fields: object) -> None:
        with self.log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tool": tool, **fields}, ensure_ascii=False) + "\n")


@contextmanager
def serve(sessions: tuple[HistorySession, ...], state: Path, log: Path) -> Iterator[int]:
    state.mkdir()
    retriever = HistorySearch(state / "history.sqlite3", sessions, log)
    mcp = FastMCP(
        "longmemeval", stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=["127.0.0.1:*", "host.docker.internal:*"], enable_dns_rebinding_protection=True,
        ),
    )
    hints = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    mcp.add_tool(retriever.search, name="search", description=SEARCH_DESCRIPTION, annotations=hints)
    mcp.add_tool(retriever.get_document, name="get_document", description=READ_DESCRIPTION, annotations=hints)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(mcp.streamable_http_app(), log_level="warning"))
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 10
            while not server.started and worker.is_alive() and monotonic() < deadline:
                sleep(0.05)
            if not server.started:
                raise RuntimeError("LongMemEval history MCP did not start")
            yield listener.getsockname()[1]
        finally:
            server.should_exit = True
            worker.join(15)
            if worker.is_alive():
                raise RuntimeError("LongMemEval history MCP did not stop")
