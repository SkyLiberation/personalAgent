"""Locate matches in the canonical plain-text body without selecting evidence."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol

from pydantic import Field

from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.application.artifacts.models import (
    ArtifactTextSnapshot,
    artifact_file_path,
    ContentDigest,
    TextPosition,
)
from personal_agent.application.artifacts.text_coordinates import TextCoordinates
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .observation_bounds import MAX_OBSERVATION_PAYLOAD_CHARS, serialized_length
from .source_reading import FilePathArguments, ReturnedSourceLine


@dataclass(frozen=True, slots=True)
class Utf8Match:
    """Half-open byte offsets in the authorized UTF-8 snapshot."""

    start_byte: int
    end_byte: int


class TextMatcher(Protocol):
    def find(
        self, text: str, *, keyword: str, regex: bool
    ) -> tuple[Utf8Match, ...]: ...


class GrepFileArguments(FilePathArguments):
    keyword: str = Field(
        min_length=1, max_length=400, description="搜索正文的字面词或正则表达式。"
    )
    regex: bool = Field(
        default=False, description="默认字面匹配；为 true 时使用 ripgrep 正则。"
    )
    result_offset: int = Field(
        default=0,
        ge=0,
        description="搜索结果分页偏移；续页原样使用 next_offset，不是文件行号。",
    )


class FileSearchResult(GrepFileArguments):
    content_digest: ContentDigest
    eof_position: TextPosition
    lines: tuple[ReturnedSourceLine, ...]
    total_lines: int
    matched_record_count: int
    next_offset: int | None
    explanation: str = Field(
        default_factory=lambda: DEFAULT_PROMPTS.render("conversation.search.explanation")
    )


class SourceSearchResult(FileSearchResult):
    resource_ref: ResourceRef


def search_workspace_text(
    content: bytes, *, arguments: GrepFileArguments, matcher: TextMatcher, prompts: PromptCatalog,
) -> FileSearchResult:
    text = content.decode("utf-8").replace("\r\n", "\n")
    return _search(text, digest=sha256(content).hexdigest(), arguments=arguments,
                   matcher=matcher, prompts=prompts, max_chars=MAX_OBSERVATION_PAYLOAD_CHARS)


def grep_file_text(
    snapshot: ArtifactTextSnapshot,
    *,
    arguments: GrepFileArguments,
    matcher: TextMatcher,
    max_chars: int = MAX_OBSERVATION_PAYLOAD_CHARS,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> SourceSearchResult:
    if artifact_file_path(snapshot.resource_ref) != arguments.file_path:
        raise ValueError(prompts.render("conversation.search.snapshot_mismatch"))
    result = _search(snapshot.content, digest=snapshot.content_digest, arguments=arguments,
                     matcher=matcher, prompts=prompts, max_chars=max_chars, ref=snapshot.resource_ref)
    assert isinstance(result, SourceSearchResult)
    return result


def _search(
    text: str, *, digest: ContentDigest, arguments: GrepFileArguments, matcher: TextMatcher,
    prompts: PromptCatalog, max_chars: int, ref: ResourceRef | None = None,
) -> FileSearchResult:
    coordinates = TextCoordinates(text)
    records = [line.text for line in coordinates.lines]
    boundaries = [0]
    for line in coordinates.lines:
        boundaries.append(
            boundaries[-1] + len((line.text + line.line_ending).encode("utf-8"))
        )
    match_columns: dict[int, int] = {}
    for match in matcher.find(text, keyword=arguments.keyword, regex=arguments.regex):
        if not 0 <= match.start_byte <= match.end_byte <= boundaries[-1]:
            raise ValueError(prompts.render("conversation.search.match_out_of_bounds"))
        if match.start_byte == boundaries[-1]:
            continue
        first = bisect_right(boundaries, match.start_byte)
        last = bisect_right(boundaries, max(match.start_byte, match.end_byte - 1))
        for number in range(first, last + 1):
            if number not in match_columns:
                local = max(0, match.start_byte - boundaries[number - 1])
                prefix = records[number - 1].encode("utf-8")[:local].decode("utf-8", errors="ignore")
                match_columns[number] = len(prefix)
    ordered = sorted(match_columns)
    if arguments.result_offset > len(ordered):
        raise ValueError(prompts.render("conversation.search.offset_out_of_bounds"))
    selected: list[ReturnedSourceLine] = []
    result = FileSearchResult(
        **arguments.model_dump(),
        lines=(),
        content_digest=digest,
        eof_position=coordinates.eof_position,
        total_lines=len(records),
        matched_record_count=len(ordered),
        next_offset=None,
        explanation=prompts.render("conversation.search.explanation"),
    )
    if ref is not None:
        result = SourceSearchResult(**result.model_dump(), resource_ref=ref)
    for number in ordered[arguments.result_offset :]:
        original = records[number - 1]
        start = max(0, match_columns[number] - 160) if len(original) > 2000 else 0
        line = ReturnedSourceLine(
            line=number,
            text=original[start : start + 2000],
            start_column=start + 1,
            line_length=len(original),
        )
        candidate = result.model_copy(
            update={"lines": (*selected, line), "next_offset": len(ordered)}
        )
        if (
            serialized_length({"ok": True, **candidate.model_dump(mode="json")})
            > max_chars
        ):
            if not selected:
                raise ValueError(
                    prompts.render("conversation.search.record_capacity_exceeded")
                )
            break
        selected.append(line)
    after = arguments.result_offset + len(selected)
    return result.model_copy(
        update={
            "lines": tuple(selected),
            "next_offset": after if after < len(ordered) else None,
        }
    )
