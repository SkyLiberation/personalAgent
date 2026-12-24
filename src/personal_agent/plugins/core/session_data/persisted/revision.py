"""Encode a committed Turn revision and rebuild its full trace on a cold read."""

from dataclasses import dataclass, field
from datetime import datetime
from math import copysign
from threading import Lock
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import (
    InteractionTrace,
)

_REVISION_FIELDS = {"messages", "revision"}


class _SequenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: int = Field(ge=0)
    items: list[JsonValue]


class RevisionDelta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["turn-delta-v1"] = "turn-delta-v1"
    base_revision: int = Field(ge=1)
    fields: dict[str, JsonValue]
    sequences: dict[str, _SequenceUpdate]


def difference(trace: InteractionTrace, previous: InteractionTrace) -> RevisionDelta:
    fields: list[str] = []
    starts: dict[str, int] = {}
    suffixes: dict[str, tuple[object, ...]] = {}
    for name in InteractionTrace.model_fields:
        if name in _REVISION_FIELDS:
            continue
        old, new = getattr(previous, name), getattr(trace, name)
        if old is new:
            continue
        if isinstance(old, tuple) and isinstance(new, tuple):
            start = min(len(old), len(new))
            for index, (left, right) in enumerate(zip(old, new)):
                if not _same_value(left, right):
                    start = index
                    break
            if start == len(old) == len(new):
                continue
            starts[name] = start
            suffixes[name] = new[start:]
        elif not _same_value(old, new):
            fields.append(name)

    values = trace.model_copy(update=suffixes).model_dump(mode="json", include=set(fields) | starts.keys())
    return RevisionDelta(
        base_revision=previous.revision,
        fields={key: values[key] for key in fields},
        sequences={key: _SequenceUpdate(start=start, items=values[key]) for key, start in starts.items()},
    )


def _same_value(left, right) -> bool:
    # Tool payloads can contain JSON values that compare equal in Python but serialize differently.
    if left is right:
        return True
    if type(left) is not type(right):
        return False
    if isinstance(left, BaseModel):
        return _same_value(vars(left), vars(right)) and _same_value(left.model_extra, right.model_extra)
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_value(value, right[key]) for key, value in left.items())
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(_same_value(a, b) for a, b in zip(left, right))
    if isinstance(left, datetime):
        return left.isoformat() == right.isoformat()
    if isinstance(left, float) and left == right == 0.0:
        return copysign(1.0, left) == copysign(1.0, right)
    return left == right


def _apply_delta(facts: dict[str, JsonValue], delta: RevisionDelta) -> None:
    if (
        delta.fields.keys() | delta.sequences.keys()
    ) & _REVISION_FIELDS or delta.fields.keys() & delta.sequences.keys():
        raise ConversationOperationConflict("轮次修订字段冲突")
    if (delta.fields.keys() | delta.sequences.keys()) & {"turn_id", "session_id", "principal"}:
        raise ConversationOperationConflict("轮次身份不能被修改")
    facts.update(delta.fields)
    for name, update in delta.sequences.items():
        source = facts.get(name)
        if not isinstance(source, list) or update.start > len(source):
            raise ConversationOperationConflict("轮次修订序列起点不合法")
        facts[name] = source[: update.start] + update.items


@dataclass(frozen=True)
class TurnHistory:
    """The live head is retained, older versions are materialized only on demand."""

    initial: InteractionTrace
    predecessor_revision: int | None
    changes: tuple[RevisionDelta, ...] = ()

    @property
    def revision(self) -> int:
        return len(self.changes) + 1

    _live: InteractionTrace | None = field(default=None, repr=False, compare=False)

    _lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)

    @property
    def latest(self) -> InteractionTrace:
        if self._live is None:
            with self._lock:
                if self._live is None:
                    object.__setattr__(self, "_live", self.restore(self.revision))
        return self._live

    def restore(self, revision: int) -> InteractionTrace:
        if not 1 <= revision <= self.revision:
            raise ConversationOperationConflict("不存在的轮次修订")
        if revision == 1:
            return self.initial
        facts = self.initial.model_dump(mode="json", exclude={"messages"})
        for change in self.changes[: revision - 1]:
            _apply_delta(facts, change)
        return InteractionTrace.model_validate({**facts, "messages": self.initial.messages, "revision": revision})

    def extend(self, change: RevisionDelta, live: InteractionTrace | None) -> "TurnHistory":
        if change.base_revision != self.revision:
            raise ConversationOperationConflict("轮次修订不连续")
        return TurnHistory(self.initial, self.predecessor_revision, (*self.changes, change), live)
