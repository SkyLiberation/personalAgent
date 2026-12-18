"""Optional, disposable checkpoints for full-session projections."""

from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

from pydantic import TypeAdapter

S = TypeVar("S")


@dataclass(frozen=True, slots=True)
class StateSchema(Generic[S]):
    """Bump version whenever the fold changes, even if its JSON remains valid."""

    version: int
    adapter: TypeAdapter[S]

    def __post_init__(self) -> None:
        if type(self.version) is not int or self.version < 0 or not isinstance(self.adapter, TypeAdapter):
            raise ValueError("投影缓存需要非负整数版本和状态校验器")

    def encode(self, state: S) -> bytes:
        raw = self.adapter.dump_json(state, round_trip=True, warnings="error")
        if self.decode(raw) != state:
            raise ValueError("会话投影状态无法无损保存")
        return raw

    def decode(self, raw: bytes) -> S:
        return self.adapter.validate_json(raw, strict=True)


@dataclass(frozen=True, slots=True)
class ProjectionHead:
    identity: str
    through: int


@dataclass(frozen=True, slots=True)
class Checkpoint:
    key: str
    version: int
    through: int
    payload: bytes


class ProjectionCache(Protocol):
    def load(self, head: ProjectionHead, keys: tuple[str, ...]) -> tuple[Checkpoint, ...]: ...

    def save(self, head: ProjectionHead, rows: tuple[Checkpoint, ...]) -> None: ...
