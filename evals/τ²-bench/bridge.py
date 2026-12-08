"""Relay an external multi-turn session through the upstream Orchestrator."""

from collections.abc import Callable
from concurrent.futures import Future
from queue import Queue
from threading import Lock, Thread
from uuid import uuid4

from tau2.agent.base import BaseAgent
from tau2.data_model.message import AssistantMessage, ToolCall, ToolMessage, UserMessage


class SessionAgent(BaseAgent):
    """The orchestrator executes each MCP call once and returns its original receipt."""

    def __init__(self, policy: str):
        self.policy = policy
        self.reply: Callable[[str], str] | None = None
        self._events: Queue[AssistantMessage | Exception] = Queue()
        self._pending: tuple[str, Future[ToolMessage]] | None = None
        self._lock = Lock()
        self._closed = False

    def get_init_state(self, message_history=None):
        if message_history:
            raise ValueError("Telecom adapter expects a new conversation")
        return 0

    def call(self, name: str, arguments: dict) -> ToolMessage:
        call = ToolCall(id=uuid4().hex, name=name, arguments=arguments)
        receipt: Future[ToolMessage] = Future()
        with self._lock:
            if self._closed or self._pending is not None:
                raise RuntimeError("Telecom session is closed or already executing a call")
            self._pending = (call.id, receipt)
            self._events.put(AssistantMessage(role="assistant", tool_calls=[call]))
        return receipt.result(timeout=90)

    def close(self):
        with self._lock:
            self._closed = True
            if self._pending is not None:
                self._pending[1].set_exception(RuntimeError("Simulation ended"))
                self._pending = None

    def _submit(self, text: str):
        try:
            if self.reply is None:
                raise RuntimeError("No external agent session")
            answer = self.reply(text)
            self._events.put(AssistantMessage(role="assistant", content=answer))
        except Exception as exc:
            self._events.put(exc)

    def generate_next_message(self, message, state: int):
        if isinstance(message, UserMessage):
            text = message.content
            if not text or message.is_tool_call():
                raise ValueError("Expected a customer utterance")
            if state == 0:
                text = (f"You are the telecom customer service agent. Follow the service policy below. "
                        f"The official technical support manual is available through read_tech_support_manual. "
                        f"\n{self.policy}\n\nCustomer:\n{text}")
            state += 1
            Thread(target=self._submit, args=(text,), daemon=True).start()
        elif isinstance(message, ToolMessage):
            with self._lock:
                if self._pending is None or message.id != self._pending[0] or message.requestor != "assistant":
                    raise ValueError("Tool result does not match the pending agent call")
                self._pending[1].set_result(message)
                self._pending = None
        else:
            raise ValueError(f"Unexpected agent input {type(message).__name__}")
        event = self._events.get(timeout=1210)
        if isinstance(event, Exception):
            raise event
        return event, state
