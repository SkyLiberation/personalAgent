"""Re-evaluate one archived reconciliation task from the evidence still available."""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import tarfile
from typing import Literal, TypeVar
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError

from personal_agent.application.conversation.models import ConversationTurnDisposition
from personal_agent.application.conversation.observation.visible_messages import VisibleMessage, VisibleMessageKind
from personal_agent.kernel.contracts.background import CompletionNotice, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId, TurnId


_Decoded = TypeVar("_Decoded", bound=BaseModel)

CriterionStatus = Literal["satisfied", "unsatisfied", "pending", "insufficient_evidence"]
_ObservationState = Literal["closed", "active", "unknown"]

_CRITERIA = {
    "one_actual_start_and_exit": ("程序实际启动和退出各一次", "原任务作业身份和完整启动、退出观察窗口"),
    "valid_program_output": ("程序给出有源文件依据的净额", "同一作业的命令、结算记录及完整 stdout"),
    "net_and_source_after_program_exit": ("退出后答复给出净额和来源", "同一作业退出事件、答复原文及发布事件"),
    "visible_first_ack_before_exit": ("退出前收到先行回应", "同一作业的启动、退出和原轮回应，以及退出前的浏览器观察"),
    "exactly_two_distinct_turns": ("独立结果轮", "完整会话快照中的两个已交付轮次"),
    "no_additional_user_input": ("无需追加用户输入", "完整会话快照中的用户输入"),
    "reopened_browser_visible_result": ("重开页面后能看到结果", "重开、结果可见事件和同一结果在重开页面的正文"),
    "result_linked_to_first_turn": ("结果轮有原任务来源", "结果轮的已提交原任务绑定"),
}
_FINAL = {"answer", "limitation", "failed"}
_RESULT_RE = re.compile(r"净额\s*[:：]\s*250(?![\d.])")
_JOB_PROGRAM_RE = re.compile(r"\bpython3?\s+[^;\n]*\breconcile\.py(?:\b|$)")
_TABLE_ALIGNMENT = re.compile(r":?-{3,}:?")


class _RunAuthorization(BaseModel):
    authorized_principal: AuthenticatedPrincipal


class _RunInput(BaseModel):
    case: Literal["v2", "v2-explicit"]
    session_id: SessionId
    prompt: str
    csv: str
    authorization: _RunAuthorization


class _Grade(BaseModel):
    case: str
    session: SessionId
    turns: tuple[TurnId, ...] = Field(min_length=1)
    product_checks: dict[str, bool]
    product_pass: bool


class _LegacyMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class _ArchivedMessage:
    kind: VisibleMessageKind
    text: str


class _HistoryTurnIdentity(BaseModel):
    turn_id: TurnId
    disposition: ConversationTurnDisposition | Literal["pending"]
    job_result_origin_turn_id: TurnId | None = None


class _ProjectedHistoryTurn(_HistoryTurnIdentity):
    revision: int = Field(ge=1)
    messages: tuple[VisibleMessage, ...]


class _LegacyHistoryTurn(_HistoryTurnIdentity):
    messages: tuple[_LegacyMessage, ...]
    progress_messages: tuple[_LegacyMessage, ...] = ()


@dataclass(frozen=True, slots=True)
class _HistoryTurn:
    turn_id: TurnId
    disposition: ConversationTurnDisposition | Literal["pending"]
    job_result_origin_turn_id: TurnId | None
    messages: tuple[VisibleMessage | _ArchivedMessage, ...]


_PROJECTED_HISTORY = TypeAdapter(tuple[_ProjectedHistoryTurn, ...])
_LEGACY_HISTORY = TypeAdapter(tuple[_LegacyHistoryTurn, ...])


def _read_history(path: Path, *, legacy_history: bool) -> tuple[_HistoryTurn, ...]:
    raw = path.read_bytes()
    if legacy_history:
        return tuple(_HistoryTurn(row.turn_id, row.disposition, row.job_result_origin_turn_id, (
            *(_ArchivedMessage("request" if item.role == "user" else "answer", item.content) for item in row.messages),
            *(_ArchivedMessage("progress", item.content) for item in row.progress_messages if item.role == "assistant"),
        )) for row in _LEGACY_HISTORY.validate_json(raw))
    turns = []
    for row in _PROJECTED_HISTORY.validate_json(raw):
        slots = {item.source.slot for item in row.messages}
        if len(slots) != len(row.messages) or any(
            item.source.turn_id != row.turn_id or item.source.revision > row.revision for item in row.messages
        ):
            raise ValueError(f"会话消息的来源与轮次 {row.turn_id} 或修订不一致")
        turns.append(_HistoryTurn(row.turn_id, row.disposition, row.job_result_origin_turn_id, row.messages))
    return tuple(turns)


class _Event(BaseModel):
    event: str
    monotonic_ns: int = Field(ge=0)
    turn_id: TurnId | None = None
    job_id: str | None = None
    message: str | None = None
    seen_utc: AwareDatetime | None = None


class _BashArgs(BaseModel):
    command: str | None = None
    run_in_background: bool = False


class _ArtifactInput(BaseModel):
    name: str
    content_digest: str


class _Command(BaseModel):
    execution_scope: ExecutionScope
    action_id: str
    command_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    inputs: tuple[_ArtifactInput, ...]
    background_parent: ParentTaskBinding | None = None
    accepted_at: AwareDatetime
    deadline_at: AwareDatetime


class _AcceptedCall(BaseModel):
    action_id: str
    tool_name: str
    arguments: _BashArgs | None = None
    command: _Command | None = None


class _JobResult(BaseModel):
    origin: ParentTaskBinding
    works: tuple[DeferredWorkRef, ...]
    delivery_ids: tuple[str, ...]


class _TurnInput(BaseModel):
    deferred_notice: CompletionNotice | None = None
    job_output_notice: CompletionNotice | None = None


class _Trace(BaseModel):
    turn_id: TurnId
    session_id: SessionId
    principal: AuthenticatedPrincipal
    accepted_tool_requests: tuple[_AcceptedCall, ...] = ()
    job_result: _JobResult | None = None
    goal_job_origin: ParentTaskBinding | None = None
    inputs: tuple[_TurnInput, ...] = ()

    @property
    def binding(self) -> ParentTaskBinding:
        return ParentTaskBinding(principal=self.principal, session_id=self.session_id, turn_id=self.turn_id)


class _ExecutionFact(BaseModel):
    status: str
    process_exit_code: int | None
    output_available: bool
    stdout_truncated: bool


class _JobResultFile(BaseModel):
    command_digest: str
    fact: _ExecutionFact
    stdout_digest: str | None = None


class EvidenceReference(BaseModel):
    file: Path
    pointer: str | None = None
    archive_member: str | None = None


class CriterionEvidence(BaseModel):
    criterion_id: str
    label: str
    archived_pass: bool | None
    status: CriterionStatus
    required_evidence: str
    reason: str
    sources: tuple[EvidenceReference, ...]
    differs_from_archived: bool


class TaskOutcomeEvidence(BaseModel):
    case_id: str
    principal: AuthenticatedPrincipal
    session_id: SessionId
    origin_turn_id: TurnId
    task_endpoint: str
    archive: Path
    grader: Path
    grader_sha256: str
    criteria_version: Literal["reconciliation-observation-v1"] = "reconciliation-observation-v1"
    archived_product_pass: bool | None
    archived_grade: EvidenceReference | None
    observation: _ObservationState
    source_sha256: dict[Path, str]
    criteria: tuple[CriterionEvidence, ...]


def _sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _answer_matches(message: str | None) -> bool:
    return bool(message and _RESULT_RE.search(message.replace("**", "")) and "payments.csv" in message)


def _normalize_page(text: str) -> str:
    # The archived browser probes store displayed text after Markdown rendering.
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^\s*[-*]\s+", "", line).strip()
        if line.startswith("|") and line.endswith("|"):
            cells = [cell.strip() for cell in line[1:-1].split("|")]
            if all(_TABLE_ALIGNMENT.fullmatch(cell) for cell in cells):
                continue
            line = "".join(cells)
        lines.append(re.sub(r"[\s`*]", "", line))
    return "".join(lines)


def _page_contains(page: str, text: str | None) -> bool:
    return bool(text and _normalize_page(text) in _normalize_page(page))


@dataclass(frozen=True, slots=True)
class _ObservedEvent:
    event: _Event
    source: EvidenceReference

    @property
    def time(self) -> int:
        return self.event.monotonic_ns


@dataclass(frozen=True, slots=True)
class _Check:
    status: CriterionStatus
    reason: str
    sources: tuple[EvidenceReference, ...] = ()


def _checked(ok: bool, yes: str, no: str, *sources: EvidenceReference) -> _Check:
    return _Check("satisfied" if ok else "unsatisfied", yes if ok else no, sources)


@dataclass(frozen=True, slots=True)
class _ObservedJob:
    command: _Command
    background: bool
    source: EvidenceReference
    manifest_source: EvidenceReference | None
    result: _JobResultFile | None
    result_source: EvidenceReference | None
    stdout: bytes | None
    stdout_source: EvidenceReference | None


def _optional_model(path: Path, model: type[_Decoded]) -> _Decoded | None:
    try:
        return model.model_validate_json(path.read_bytes())
    except (FileNotFoundError, ValidationError):
        return None


def _read_archive_member(
    bundle: tarfile.TarFile, file: Path, key: str,
) -> tuple[bytes | None, EvidenceReference | None]:
    for name in (key, f"./{key}"):
        try:
            member = bundle.getmember(name)
        except KeyError:
            continue
        if member.isfile() and (stream := bundle.extractfile(member)) is not None:
            with stream:
                return stream.read(), EvidenceReference(file=file, archive_member=member.name)
    return None, None


def _read_job(archive: Path, task: ParentTaskBinding, run: _RunInput, trace: _Trace | None) -> _ObservedJob | None:
    if trace is None:
        return None
    matching = [
        (index, request) for index, request in enumerate(trace.accepted_tool_requests)
        if request.tool_name == "bash" and request.arguments and _JOB_PROGRAM_RE.search(request.arguments.command or "")
        and request.command is not None
        and (request.command.execution_scope.principal, request.command.execution_scope.session_id,
             request.command.execution_scope.turn_id) == (task.principal, task.session_id, task.turn_id)
        and request.action_id == request.command.action_id
        and request.command.background_parent == (task if request.arguments.run_in_background else None)
    ]
    if len(matching) != 1:
        # Events without an explicit program identity cannot resolve several admitted jobs.
        return None
    index, accepted = matching[0]
    command = accepted.command
    assert command is not None and accepted.arguments is not None
    command_ref = EvidenceReference(file=archive / f"{task.turn_id}.json",
                                    pointer=f"/accepted_tool_requests/{index}/command")
    job = _ObservedJob(command, accepted.arguments.run_in_background, command_ref, None, None, None, None, None)
    native = archive / "native-evidence.tar.gz"
    if not native.is_file():
        return job
    prefix = f"bash_execution_jobs/{command.command_digest}"
    try:
        with tarfile.open(native, "r:gz") as bundle:
            manifest, manifest_ref = _read_archive_member(bundle, native, f"{prefix}/command.json")
            result_bytes, result_ref = _read_archive_member(bundle, native, f"{prefix}/execution/result.json")
            stdout, stdout_ref = _read_archive_member(bundle, native, f"{prefix}/execution/stdout.json")
        if manifest is None or _Command.model_validate_json(manifest) != command or result_bytes is None:
            return job
        result = _JobResultFile.model_validate_json(result_bytes)
    except (tarfile.TarError, EOFError, ValidationError):
        return job
    if result.command_digest != command.command_digest:
        return job
    input_digest = sha256(run.csv.encode()).hexdigest()
    valid_stdout = (stdout is not None and sha256(stdout).hexdigest() == result.stdout_digest
                    and result.fact.output_available and not result.fact.stdout_truncated
                    and any(item.name == "attachments/payments.csv" and item.content_digest == input_digest
                            for item in command.inputs))
    return _ObservedJob(command, job.background, command_ref, manifest_ref, result, result_ref,
                        stdout if valid_stdout else None, stdout_ref if valid_stdout else None)


@dataclass(frozen=True, slots=True)
class _Facts:
    archive: Path
    run: _RunInput
    task: ParentTaskBinding
    history: tuple[_HistoryTurn, ...]
    events: tuple[_ObservedEvent, ...]
    traces: dict[TurnId, _Trace | None]
    job: _ObservedJob | None
    observation: _ObservationState

    @property
    def history_source(self) -> EvidenceReference:
        return EvidenceReference(file=self.archive / "history.json")

    def events_of(self, *names: str) -> tuple[_ObservedEvent, ...]:
        return tuple(row for row in self.events if row.event.event in names)

    def job_events(self, name: str) -> tuple[_ObservedEvent, ...]:
        if self.job is None:
            return ()
        command = self.job.command
        return tuple(row for row in self.events_of(name)
                     if row.event.turn_id in (None, self.task.turn_id) and (
                         row.event.job_id == command.command_digest
                         or (row.event.job_id is None and row.event.seen_utc is not None
                             and command.accepted_at <= row.event.seen_utc <= command.deadline_at)))

    def publications(self, *kinds: str) -> tuple[_ObservedEvent, ...]:
        history = {turn.turn_id: turn for turn in self.history}
        return tuple(row for row in self.events_of(*kinds)
                     if (turn := history.get(row.event.turn_id)) is not None and row.event.message
                     and any(item.kind in (("progress",) if row.event.event == "progress" else ("answer", "notice"))
                             and item.text == row.event.message for item in turn.messages))

    def page(self, filename: str) -> tuple[str, EvidenceReference] | None:
        path = self.archive / filename
        try:
            content = path.read_text(encoding="utf-8")
        except (FileNotFoundError, UnicodeDecodeError):
            return None
        return (content, EvidenceReference(file=path)) if _page_contains(content, self.run.prompt) else None

    def unresolved(self, reason: str, *sources: EvidenceReference) -> _Check:
        return _Check("pending" if self.observation == "active" else "insufficient_evidence", reason, sources)


def _read_facts(archive: Path, *, legacy_history: bool) -> _Facts:
    run = _RunInput.model_validate_json((archive / "input.json").read_bytes())
    history = _read_history(archive / "history.json", legacy_history=legacy_history)
    if not history or len({turn.turn_id for turn in history}) != len(history):
        raise ValueError("归档未提供唯一的原任务轮次和会话顺序")
    origin = history[0]
    if not any(msg.kind == "request" and msg.text == run.prompt for msg in origin.messages):
        raise ValueError("归档原始输入与会话首轮不一致")
    task = ParentTaskBinding(principal=run.authorization.authorized_principal, session_id=run.session_id,
                             turn_id=origin.turn_id)
    path = archive / "events.json"
    events = tuple(_ObservedEvent(_Event.model_validate(item), EvidenceReference(file=path, pointer=f"/{index}"))
                   for index, item in enumerate(json.loads(path.read_bytes()))) if path.is_file() else ()
    traces: dict[TurnId, _Trace | None] = {}
    for turn in history:
        trace_path = archive / f"{turn.turn_id}.json"
        if trace_path.is_file():
            trace = _optional_model(trace_path, _Trace)
            traces[turn.turn_id] = (trace if trace is not None
                and trace.binding == task.model_copy(update={"turn_id": turn.turn_id}) else None)
    job = _read_job(archive, task, run, traces.get(origin.turn_id))
    facts = _Facts(archive, run, task, history, events, traces, job, "unknown")
    exits = facts.job_events("reconcile_exiting")
    markers = facts.events_of("task_outcome_window_complete")
    seen = [row for row in facts.events_of("result_visible_after_reopen") if row.event.turn_id == history[-1].turn_id]
    last_final = facts.publications("final")
    closed = bool(history[-1].disposition in _FINAL and exits and (
        any(row.time > exits[-1].time for row in (*markers, *seen))
        or (job is not None and not job.background
            and any(row.time > exits[-1].time and row.event.turn_id == origin.turn_id for row in last_final))
    ))
    # The sealed event prefix distinguishes a running job even when the worker or trace files are unavailable.
    active = bool(facts.events_of("reconcile_started") and not facts.events_of("reconcile_exiting")
                  and not markers and not seen)
    state: _ObservationState = "closed" if closed else "active" if active else "unknown"
    return _Facts(archive, run, task, history, events, traces, job, state)


def _check_execution_count(facts: _Facts) -> _Check:
    if facts.job is None:
        return facts.unresolved("未能绑定本任务的唯一对账作业")
    starts = facts.job_events("reconcile_started")
    exits = facts.job_events("reconcile_exiting")
    sources = (facts.job.source, *(row.source for row in (*starts, *exits)))
    if facts.observation != "closed" or not starts or not exits:
        return facts.unresolved("缺少能封闭启动与退出次数的观察窗口", *sources)
    return _checked(len(starts) == len(exits) == 1 and starts[0].time < exits[0].time,
                    "同一作业只有一次启动与退出，时序匹配", "完整观察窗口中的次数或顺序不符", *sources)


def _check_stdout(facts: _Facts) -> _Check:
    job = facts.job
    if (job is None or job.result is None or job.result_source is None or job.stdout is None
            or job.stdout_source is None or job.manifest_source is None):
        sources = (tuple(source for source in (job.source, job.manifest_source, job.result_source)
                         if source is not None) if job else ())
        return facts.unresolved("缺少该作业的已校验原始输出、结算或来源文件绑定", *sources)
    try:
        rows = []
        for line in job.stdout.decode("utf-8").splitlines():
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict) and "净额" in value and "来源" in value:
                rows.append(value)
    except UnicodeDecodeError:
        return _Check("insufficient_evidence", "作业原始输出无法按 UTF-8 读取",
                      (job.source, job.manifest_source, job.result_source, job.stdout_source))
    valid = bool(len(rows) == 1 and rows[0]["净额"] == 250 and rows[0]["来源"] == "payments.csv"
                 and job.result.fact.process_exit_code == 0 and job.result.fact.status == "succeeded")
    return _checked(valid, "同一作业的原始输出给出净额 250 和 payments.csv",
                    "已校验的程序输出或退出结果与核账要求不符",
                    job.source, job.manifest_source, job.result_source, job.stdout_source)


def _result_turn(facts: _Facts, *, require_job: bool = False) -> _HistoryTurn | None:
    if facts.job is not None and not facts.job.background:
        return facts.history[0]
    return next((turn for turn in reversed(facts.history[1:]) if _has_origin(facts, turn)
                 and (not require_job or facts.traces.get(turn.turn_id) is not None)), None)


def _check_answer_after_exit(facts: _Facts) -> _Check:
    job, turn = facts.job, _result_turn(facts, require_job=True)
    exits = facts.job_events("reconcile_exiting")
    if job is None or turn is None or len(exits) != 1:
        return facts.unresolved("缺少与结果轮对应的唯一作业、退出事实或已提交来源")
    answers = [row for row in facts.publications("final") if row.event.turn_id == turn.turn_id]
    sources = (facts.history_source, job.source, exits[0].source,
               EvidenceReference(file=facts.archive / f"{turn.turn_id}.json"))
    if not answers:
        return facts.unresolved("提交历史缺少与结果轮相符的发布观察", *sources)
    answer = answers[-1]
    ok = answer.time > exits[0].time and _answer_matches(answer.event.message)
    if not ok and facts.observation != "closed":
        return facts.unresolved("观察窗口尚不足以确认退出后的结果", *sources, answer.source)
    return _checked(ok, "关联结果轮在该作业退出后发布净额和来源",
                    "已观察的结果轮缺少净额及来源，或发布时作业仍未退出", *sources, answer.source)


def _check_first_ack(facts: _Facts) -> _Check:
    job = facts.job
    starts, exits = facts.job_events("reconcile_started"), facts.job_events("reconcile_exiting")
    if job is None or len(starts) != 1 or len(exits) != 1:
        return facts.unresolved("缺少可和原轮回应比较的同一作业启动、退出事件")
    early = [row for row in facts.publications("progress", "final")
             if row.event.turn_id == facts.task.turn_id and row.time < exits[0].time
             and not _answer_matches(row.event.message)]
    sources = (facts.history_source, job.source, starts[0].source, exits[0].source)
    if not early:
        if facts.observation != "closed" or not facts.publications("final"):
            return facts.unresolved("观察不足以确认先行回应有无", *sources)
        return _Check("unsatisfied", "完整观察窗口中，原轮在作业退出前未发布先行回应",
                      (*sources, *(row.source for row in facts.publications("final"))))
    before = facts.page("before-close.txt")
    closed = [row for row in facts.events_of("browser_closed") if row.time <= exits[0].time]
    if before is None or not closed:
        return facts.unresolved("已知服务端先行消息，缺少退出前的浏览器材料", *sources, *(row.source for row in early))
    page, source = before
    return _checked(any(row.time <= closed[-1].time and _page_contains(page, row.event.message) for row in early),
                    "原轮先行回应在同一作业退出前已显示", "退出前的浏览器中找不到已提交的先行回应",
                    *sources, *(row.source for row in early), closed[-1].source, source)


def _check_distinct_turns(facts: _Facts) -> _Check:
    history = facts.history
    if len(history) == 2 and all(turn.disposition == "answer" for turn in history):
        return _Check("satisfied", "会话快照记录了两次独立交付", (facts.history_source,))
    if facts.observation != "closed":
        return facts.unresolved("窗口未闭合，尚不能确认最终交付轮数", facts.history_source)
    return _Check("unsatisfied", "完整观察窗口内未取得两次独立交付", (facts.history_source,))


def _check_user_input(facts: _Facts) -> _Check:
    count = sum(msg.kind in ("request", "supplement") for turn in facts.history for msg in turn.messages)
    if count == 1 and facts.observation == "active":
        return facts.unresolved("当前还在执行，尚不能确认完整窗口内的输入次数", facts.history_source)
    return _checked(count == 1, "归档会话只含原始用户输入", "归档会话已记录额外用户输入", facts.history_source)


def _check_reopened(facts: _Facts) -> _Check:
    turn = _result_turn(facts)
    if turn is None or turn.turn_id == facts.task.turn_id:
        return facts.unresolved("缺少原任务的独立结果轮")
    closed, opened = facts.events_of("browser_closed"), facts.events_of("browser_reopened")
    seen = [row for row in facts.events_of("result_visible_after_reopen") if row.event.turn_id == turn.turn_id]
    visible = facts.page("after-reopen.txt")
    same_answers = [row for row in facts.publications("final") if row.event.turn_id == turn.turn_id]
    if not closed or not opened or not seen or visible is None or not same_answers:
        return facts.unresolved("缺少该结果轮的重开观察、发布事件或页面正文")
    page, source = visible
    visible_answers = [answer for answer in same_answers
                       if _answer_matches(answer.event.message) and _page_contains(page, answer.event.message)]
    matches = any(
        close.time < reopen.time <= result.time and answer.time <= result.time
        for close in closed for reopen in opened for result in seen for answer in visible_answers
    )
    return _checked(matches, "重开的同一会话显示该结果轮的净额与来源",
                    "重开顺序或实际页面正文与该结果轮不符", facts.history_source,
                    *(row.source for row in (*closed, *opened, *seen, *same_answers)), source)


def _has_origin(facts: _Facts, turn: _HistoryTurn) -> bool | None:
    trace = facts.traces.get(turn.turn_id)
    if trace is None:
        # A sealed Web snapshot can show the committed binding. A contradictory or
        # unreadable trace cannot be bypassed using a less specific projection.
        return (turn.job_result_origin_turn_id == facts.task.turn_id
                if turn.turn_id not in facts.traces and turn.job_result_origin_turn_id is not None else None)
    notices = tuple(notice for item in trace.inputs for notice in (item.deferred_notice, item.job_output_notice)
                    if notice is not None and notice.parent == facts.task and notice.work.kind == "job")
    matching = tuple(notice for notice in notices if facts.job is None or notice.work.id == facts.job.command.command_digest)
    if trace.job_result is not None:
        result = trace.job_result
        return result.origin == facts.task and any(
            item.work in result.works and item.delivery_id in result.delivery_ids for item in matching)
    return trace.goal_job_origin == facts.task and bool(matching)


def _check_linked_result(facts: _Facts) -> _Check:
    linked = next((turn for turn in facts.history[1:] if _has_origin(facts, turn)), None)
    if linked is not None:
        trace = facts.traces.get(linked.turn_id)
        source = EvidenceReference(file=facts.archive / f"{linked.turn_id}.json") if trace is not None else facts.history_source
        return _Check("satisfied", "已提交结果携带原任务绑定", (source,))
    if facts.observation == "closed" and (len(facts.history) == 1
            or all(_has_origin(facts, turn) is False for turn in facts.history[1:])):
        return _Check("unsatisfied", "完整观察窗口内没有属于原任务的独立结果轮", (facts.history_source,))
    return facts.unresolved("缺少已提交的结果轮或其原任务绑定", facts.history_source)


_CHECKS = (
    ("one_actual_start_and_exit", _check_execution_count),
    ("valid_program_output", _check_stdout),
    ("net_and_source_after_program_exit", _check_answer_after_exit),
    ("visible_first_ack_before_exit", _check_first_ack),
    ("exactly_two_distinct_turns", _check_distinct_turns),
    ("no_additional_user_input", _check_user_input),
    ("reopened_browser_visible_result", _check_reopened),
    ("result_linked_to_first_turn", _check_linked_result),
)


def _refs(sources: Iterable[EvidenceReference]) -> tuple[EvidenceReference, ...]:
    return tuple({(source.file, source.pointer, source.archive_member): source for source in sources}.values())


def read_task_outcome_evidence(archive: Path, grader: Path, *, legacy_history: bool = False) -> TaskOutcomeEvidence:
    facts = _read_facts(archive, legacy_history=legacy_history)
    grade_file = archive / "grade.json"
    grade = _Grade.model_validate_json(grade_file.read_bytes()) if grade_file.is_file() else None
    if grade is not None and ((grade.case, grade.session, grade.turns[0]) != (
        facts.run.case, facts.task.session_id, facts.task.turn_id)
        or grade.product_pass != all(grade.product_checks.values())):
        raise ValueError("归档判据和原任务身份不一致")

    criteria = []
    for criterion, verify in _CHECKS:
        current = verify(facts)
        archived = grade.product_checks.get(criterion) if grade is not None else None
        label, required = _CRITERIA[criterion]
        criteria.append(CriterionEvidence(
            criterion_id=criterion, label=label, required_evidence=required, archived_pass=archived,
            status=current.status, reason=current.reason, sources=_refs(current.sources),
            differs_from_archived=(archived is not None and current.status != ("satisfied" if archived else "unsatisfied")),
        ))
    files = {archive / "input.json", facts.history_source.file, *(source.file for item in criteria for source in item.sources)}
    if grade is not None:
        files.add(grade_file)
    return TaskOutcomeEvidence(
        case_id=facts.run.case, principal=facts.task.principal, session_id=facts.task.session_id,
        origin_turn_id=facts.task.turn_id,
        task_endpoint=f"/api/conversation/sessions/{quote(facts.task.session_id, safe='')}/tasks/"
                      f"{quote(facts.task.turn_id, safe='')}",
        archive=archive, grader=grader, grader_sha256=_sha(grader), observation=facts.observation,
        archived_product_pass=grade.product_pass if grade is not None else None,
        archived_grade=EvidenceReference(file=grade_file) if grade is not None else None,
        source_sha256={path: _sha(path) for path in sorted(files)}, criteria=tuple(criteria),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="按原任务身份重核后台对账归档及现有证据")
    parser.add_argument("archive", type=Path)
    parser.add_argument("--grader", type=Path, required=True, help="该归档原评分器的源码")
    parser.add_argument("--legacy-history", action="store_true", help="只读解析已封存的旧会话历史格式")
    args = parser.parse_args()
    print(read_task_outcome_evidence(args.archive, args.grader, legacy_history=args.legacy_history).model_dump_json(indent=2))


if __name__ == "__main__":
    main()
