"""Read bounded windows using the same natural line coordinates as artifact search."""

from __future__ import annotations

from pydantic import Field

from personal_agent.application.artifacts.models import (
    ArtifactTextSnapshot,
    artifact_file_path,
    TextPosition,
)
from personal_agent.application.artifacts.text_coordinates import TextCoordinates

from .observation_bounds import MAX_OBSERVATION_PAYLOAD_CHARS, serialized_length
from .source_reading import FilePathArguments, ReturnedSourceLine, SourceReadWindow

READ_EXPLANATION_TEXT = (
    'line is the body line number; only the returned text is visible. next_read provides '
    'arguments to continue with the declared tool_read_file; reaching the end does not mean all '
    'preceding lines have been read.'
)

READ_START_LINE_OUT_OF_BOUNDS_TEXT = 'start_line is outside the body; the body has {total_lines} lines.'

READ_START_COLUMN_OUT_OF_BOUNDS_TEXT = 'start_column exceeds the body line length.'


class ReadFileArguments(FilePathArguments):
    start_line: int = Field(
        default=1, ge=1, description='Starting body line, 1-based; uses the same coordinate as line returned by search.'
    )
    limit: int = Field(
        default=200,
        ge=1,
        le=2000,
        description='Maximum number of lines to read; a continuation position is returned when output capacity is insufficient.',
    )
    start_column: int = Field(
        default=1,
        ge=1,
        description='Usually omitted; when continuing a very long line, use the value in next_read unchanged. Character positions are 1-based.',
    )


class ArtifactReadResult(SourceReadWindow):
    next_read: ReadFileArguments | None
    explanation: str = Field(
        default_factory=lambda: READ_EXPLANATION_TEXT
    )


def read_file_text(
    snapshot: ArtifactTextSnapshot,
    *,
    arguments: ReadFileArguments,
    max_chars: int = MAX_OBSERVATION_PAYLOAD_CHARS,
) -> ArtifactReadResult:
    if artifact_file_path(snapshot.resource_ref) != arguments.file_path:
        raise ValueError('The read snapshot does not match the requested resource reference.')
    coordinates = TextCoordinates(snapshot.content)
    coordinates.offset(
        TextPosition(line=arguments.start_line, column=arguments.start_column)
    )
    lines = [line.text for line in coordinates.lines]
    result = ArtifactReadResult(
        resource_ref=snapshot.resource_ref,
        total_lines=len(lines),
        lines=(),
        next_read=None,
        content_digest=snapshot.content_digest,
        eof_position=snapshot.eof_position,
        explanation=READ_EXPLANATION_TEXT,
    )
    if (arguments.start_line, arguments.start_column) == (
        snapshot.eof_position.line,
        snapshot.eof_position.column,
    ):
        return result
    if arguments.start_line > len(lines) and (lines or arguments.start_line != 1):
        raise ValueError(
            READ_START_LINE_OUT_OF_BOUNDS_TEXT.format(total_lines=len(lines)
            )
        )
    selected: list[ReturnedSourceLine] = []
    for number in range(
        arguments.start_line,
        min(len(lines), arguments.start_line + arguments.limit - 1) + 1,
    ):
        original = lines[number - 1]
        start = arguments.start_column - 1 if number == arguments.start_line else 0
        if start > len(original):
            raise ValueError(
                READ_START_COLUMN_OUT_OF_BOUNDS_TEXT
            )

        def candidate(size: int) -> ArtifactReadResult:
            end = start + size
            more = end < len(original)
            next_read = (
                arguments.model_copy(
                    update={
                        "start_line": number if more else number + 1,
                        "start_column": end + 1 if more else 1,
                    }
                )
                if more or number < len(lines)
                else None
            )
            line = ReturnedSourceLine(
                line=number,
                text=original[start:end],
                start_column=start + 1,
                line_length=len(original),
            )
            return result.model_copy(
                update={"lines": tuple([*selected, line]), "next_read": next_read}
            )

        full = candidate(len(original) - start)
        if serialized_length({"ok": True, **full.model_dump(mode="json")}) <= max_chars:
            result = full
            selected = list(result.lines)
            continue
        if selected:
            return result
        low, high = 0, min(len(original) - start, max_chars)
        while low < high:
            mid = (low + high + 1) // 2
            if (
                serialized_length(
                    {"ok": True, **candidate(mid).model_dump(mode="json")}
                )
                <= max_chars
            ):
                low = mid
            else:
                high = mid - 1
        if low == 0:
            raise ValueError('The output capacity cannot fit body text and continuation arguments.')
        return candidate(low)
    return result
