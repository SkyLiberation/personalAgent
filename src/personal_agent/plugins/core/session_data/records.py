"""Deployment-owned schemas for ignorable session records and their only host write port."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


if TYPE_CHECKING:
    from .storage import SessionStorage


class PluginRecord(BaseModel):
    """A plugin's private, non-authoritative fact. The owner declares its full name once."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    kind: ClassVar[str]
    version: ClassVar[int] = 1


_SEGMENT = r"[a-z0-9][a-z0-9._-]*"
_NAME = rf"^plugin:{_SEGMENT}(/{_SEGMENT})+$"


class StoredRecord(BaseModel):
    """Only this envelope may survive an absent owner. Never send its data to Web clients."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    kind: Literal["plugin"] = "plugin"
    name: str = Field(pattern=_NAME)
    version: int = Field(strict=True, ge=1)
    ignorable: Literal[True]
    data: dict[str, JsonValue]

    @field_validator("ignorable", mode="before")
    @classmethod
    def require_marker(cls, value: object) -> Literal[True]:
        if value is not True:
            raise ValueError("插件记录必须明确声明可忽略")
        return True


class RecordSchemas:
    def __init__(self, declarations: Iterable[tuple[str, type[PluginRecord]]]) -> None:
        self._types: dict[str, type[PluginRecord]] = {}
        for owner, model in declarations:
            if not isinstance(model, type) or not issubclass(model, PluginRecord):
                raise TypeError("插件会话记录必须继承 PluginRecord")
            name = getattr(model, "kind", None)
            if not isinstance(name, str) or not re.fullmatch(_NAME, name) or not name.startswith(f"plugin:{owner}/"):
                raise ValueError(f"会话记录须使用插件 {owner} 自己的命名空间")
            if type(model.version) is not int or model.version < 1:
                raise ValueError(f"会话记录 {name} 的版本必须为正整数")
            if name in self._types:
                raise ValueError(f"重复的会话记录类型 {name}")
            if not model.model_config.get("frozen") or model.model_config.get("extra") != "forbid":
                raise ValueError(f"会话记录 {name} 必须冻结并拒绝额外字段")
            self._types[name] = model
        # A missing record owner changes which events are visible to every projection.
        self.identity = canonical_digest({name: (model.version, model.model_json_schema()) for name, model in self._types.items()})

    def pack(self, item: PluginRecord) -> StoredRecord:
        if self._types.get(item.kind) is not type(item):
            raise ValueError("会话记录类型未注册")
        data = item.model_dump(mode="json", round_trip=True, warnings="error")
        record = StoredRecord(name=item.kind, version=item.version, ignorable=True, data=data)
        if self.unpack(record) != item:
            raise ValueError(f"会话记录 {item.kind} 无法无损保存")
        return record

    def unpack(self, record: StoredRecord) -> PluginRecord | None:
        model = self._types.get(record.name)
        if model is None:
            return None
        if record.version != model.version:
            raise ValueError(f"会话记录 {record.name} 的版本不匹配")
        return model.model_validate_json(json.dumps(record.data, allow_nan=False), strict=True)


class SessionRecords:
    """Trusted host service. A stale projection must be refreshed before another append."""

    def __init__(self, sink: SessionStorage, authorize: Callable[[AuthenticatedPrincipal], None]) -> None:
        self._sink: SessionStorage | None = sink
        self._authorize = authorize

    def close(self) -> None:
        self._sink = None

    def append(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, record: PluginRecord, *, expected_seq: int,
    ) -> int:
        sink = self._sink
        if sink is None:
            raise RuntimeError("会话记录服务已关闭")
        self._authorize(principal)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        if not isinstance(record, PluginRecord):
            raise TypeError("插件不能追加核心会话事件")
        if type(expected_seq) is not int or expected_seq < 0:
            raise ValueError("无效的会话提交位置")
        with sink.transaction(write=True, scope=(principal.tenant_id, principal.user_id, session_id)) as tx:
            tx.require_session(principal, session_id)
            if tx.head_seq(principal, session_id) != expected_seq:
                raise ConversationOperationConflict("会话提交位置已改变")
            tx.session((principal.tenant_id, principal.user_id, session_id)).append(record)
        return expected_seq + 1
