"""Store immutable model originals beside their conversation revisions."""
import os
import re
from pathlib import Path
from uuid import uuid4

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.journal import validate_turn_ref
from personal_agent.capabilities.contracts.model import ModelResponseRecord


class FileModelInvocationOriginals:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def _original_directory(self, run_ref: str, invocation_id: str) -> Path:
        validate_turn_ref(run_ref)
        if not re.fullmatch(r"[0-9a-f]{32}", invocation_id):
            raise ConversationOperationConflict("模型调用原件身份不合法")
        return self._root / run_ref / invocation_id

    @staticmethod
    def _write_immutable_original(target: Path, text: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        raw = text.encode("utf-8")
        if target.exists():
            if target.read_bytes() != raw:
                raise ConversationOperationConflict("模型原件已存在且内容冲突")
            return
        temporary = target.parent / f".{uuid4().hex[:12]}.tmp"
        try:
            with temporary.open("xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    def write_request(self, run_ref: str, invocation_id: str, text: str) -> None:
        self._write_immutable_original(self._original_directory(run_ref, invocation_id) / "request.json", text)

    def read_request(self, run_ref: str, invocation_id: str) -> str:
        return (self._original_directory(run_ref, invocation_id) / "request.json").read_text(encoding="utf-8")

    def write_response(self, run_ref: str, invocation_id: str, sequence: int, text: str) -> None:
        directory = self._original_directory(run_ref, invocation_id)
        self._write_immutable_original(directory / f"{sequence}.json", text)

    def read_responses(self, run_ref: str, invocation_id: str) -> tuple[ModelResponseRecord, ...]:
        directory = self._original_directory(run_ref, invocation_id)
        response_names = {path.name for path in directory.glob("*.json")} - {"request.json"}
        result = []
        attempts = set()
        for sequence in range(len(response_names)):
            name = f"{sequence}.json"
            if name not in response_names:
                raise ConversationOperationConflict("模型响应原件序号不连续")
            record = ModelResponseRecord.model_validate_json((directory / name).read_bytes())
            if record.invocation_id != invocation_id or record.attempt_id in attempts:
                raise ConversationOperationConflict("模型响应原件调用身份不匹配或尝试身份重复")
            attempts.add(record.attempt_id)
            result.append(record)
        return tuple(result)
