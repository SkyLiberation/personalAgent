"""Canonical digest for deterministic, replayable derivations."""

from __future__ import annotations

from hashlib import sha256
import json

from pydantic import BaseModel


def canonical_digest(value: object) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    serialized = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str,
    )
    return sha256(serialized.encode("utf-8")).hexdigest()


__all__ = ["canonical_digest"]
