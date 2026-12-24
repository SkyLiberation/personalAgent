"""Sign read positions with the deployment's independent observation identity."""

from hmac import compare_digest, digest

from personal_agent.application.conversation.observation.session_observation import (
    ObservationCursorError,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


class SignedObservationCursors:
    def __init__(self, secret: bytes) -> None:
        self._secret = secret

    def _encode(self, body: str, values: tuple[int, ...]) -> str:
        prefix = ".".join(map(str, values))
        signature = digest(self._secret, f"{body}\n{prefix}".encode(), "sha256").hex()
        return f"{prefix}.{signature}"

    def _decode(self, body: str, token: str, fields: int) -> tuple[int, ...]:
        values = token.split(".")
        if len(values) != fields + 1 or any(
            not value.isascii() or not value.isdecimal() or len(value) > 18 for value in values[:fields]
        ):
            raise ObservationCursorError("无效的会话游标")
        position = tuple(map(int, values[:fields]))
        if not compare_digest(token.encode(), self._encode(body, position).encode()):
            raise ObservationCursorError("无效的会话游标")
        return position

    @staticmethod
    def _session(principal: AuthenticatedPrincipal, session_id: SessionId) -> str:
        return f"web-session-observation-v2\n{principal.model_dump_json()}\n{session_id}"

    def encode(self, principal: AuthenticatedPrincipal, session_id: SessionId, seq: int) -> str:
        return self._encode(self._session(principal, session_id), (seq,))

    def decode(self, principal: AuthenticatedPrincipal, session_id: SessionId, token: str) -> int:
        (value,) = self._decode(self._session(principal, session_id), token, 1)
        return value

    @staticmethod
    def _task(task: ParentTaskBinding) -> str:
        return f"web-task-outcome-v2\n{task.model_dump_json()}"

    def encode_task(self, task: ParentTaskBinding, position: tuple[int, int, int, int]) -> str:
        return self._encode(self._task(task), position)

    def decode_task(self, task: ParentTaskBinding, token: str) -> tuple[int, int, int, int]:
        watermark, seq, ordinal, item_no = self._decode(self._task(task), token, 4)
        return watermark, seq, ordinal, item_no
