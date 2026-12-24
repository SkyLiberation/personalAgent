"""Store immutable model originals beside their conversation revisions."""
import os
import re
from pathlib import Path
from uuid import uuid4

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.plugins.core.session_data.journal import validate_turn_ref


class FileModelInvocationOriginals:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def _original_directory(self, run_ref: str, invocation_id: str) -> Path:
        validate_turn_ref(run_ref)
        if not re.fullmatch(r"[0-9a-f]{32}", invocation_id):
            raise ConversationOperationConflict("模型调用原件身份不合法")
        return self._root / run_ref / invocation_id

    @staticmethod
    def _write_original(target: Path, text: str, *, stage_request: bool = False) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = text.encode("utf-8")
        if target.exists():
            if target.read_bytes() == raw:
                return
            if not stage_request:
                raise ConversationOperationConflict("模型原件已存在且内容冲突")
        temporary = target.parent / f".{uuid4().hex[:12]}.tmp"
        try:
            with temporary.open("xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if stage_request:
                os.replace(temporary, target)
            else:
                try:
                    os.link(temporary, target)
                except FileExistsError:
                    if target.read_bytes() != raw:
                        raise ConversationOperationConflict("模型原件已存在且内容冲突")
            if os.name != "nt":
                directory_fd = os.open(target.parent, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            temporary.unlink(missing_ok=True)

    def write_request(self, run_ref: str, invocation_id: str, text: str) -> None:
        """Stage a request before its reference is committed by the exclusive run writer."""
        self._write_original(self._original_directory(run_ref, invocation_id) / "request.json", text, stage_request=True)

    def read_request(self, run_ref: str, invocation_id: str) -> str:
        return (self._original_directory(run_ref, invocation_id) / "request.json").read_text(encoding="utf-8")

    def _response_path(self, run_ref: str, invocation_id: str, attempt_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", attempt_id):
            raise ConversationOperationConflict("模型尝试原件身份不合法")
        return self._original_directory(run_ref, invocation_id) / f"{attempt_id}.json"

    def write_response(self, run_ref: str, invocation_id: str, attempt_id: str, text: str) -> None:
        self._write_original(self._response_path(run_ref, invocation_id, attempt_id), text)

    def read_response(self, run_ref: str, invocation_id: str, attempt_id: str) -> str | None:
        try:
            return self._response_path(run_ref, invocation_id, attempt_id).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    def write_wire_request(self, run_ref: str, invocation_id: str, attempt_id: str, text: str) -> None:
        target = self._response_path(run_ref, invocation_id, attempt_id).with_suffix(".request.json")
        self._write_original(target, text)

    def read_wire_request(self, run_ref: str, invocation_id: str, attempt_id: str) -> str | None:
        target = self._response_path(run_ref, invocation_id, attempt_id).with_suffix(".request.json")
        try:
            return target.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
