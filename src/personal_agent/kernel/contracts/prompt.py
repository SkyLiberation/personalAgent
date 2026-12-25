"""Named, versioned text used in model requests and their recorded layouts."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PromptSpec:
    name: str
    version: str
    template: str

    def render(self, **variables: object) -> str:
        return self.template.format(**variables)
