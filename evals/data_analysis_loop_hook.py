"""Opt-in analysis feedback for the evaluation Web process."""

from collections.abc import Callable
from pathlib import Path
from threading import Lock

from evals.data_analysis_history import AnalysisHistoryCompactor, ReviewHistoryEntry
from evals.data_analysis_verifier import (
    PROMPTS, REVIEWS_FILE, CapturedToolStep, ReviewPrompt, StepReview,
    build_observer as build_capture_observer, review_event,
)
from personal_agent.application.conversation.models import InteractionTrace, StepEndEvent, UserMessageEvent
from personal_agent.capabilities.contracts.model import ModelAssistantMessage, ModelToolExchange, StructuredModelClient
from personal_agent.infra.structured_model import build_structured_model_client
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.prompts import create_prompt_catalog


_FEEDBACK = {
    "zh": "数据分析核验意见。请对照原用户要求和工具结果核实这条建议。\n{feedback}",
    "en": "Data-analysis review. Check this advice against the user's requirements and the tool result.\n{feedback}",
}
_Session = tuple[AuthenticatedPrincipal, str | None]


class AnalysisLoopHook:
    def __init__(self, output: Path, client: StructuredModelClient, prompt: ReviewPrompt, language: str,
                 *, compactor: AnalysisHistoryCompactor | None = None) -> None:
        self._client = client
        self._compactor = compactor
        self._prompt = prompt
        self._template = _FEEDBACK[language]
        self._report = output / REVIEWS_FILE
        self._report.touch(exist_ok=False)
        self._lock = Lock()
        self._histories: dict[_Session, list[ReviewHistoryEntry]] = {}
        self._feedback: dict[_Session, list[tuple[ModelAssistantMessage, tuple[str, ...]]]] = {}

    def consume(
        self, event: UserMessageEvent | CapturedToolStep, assistant: ModelAssistantMessage | None,
    ) -> None:
        identity = (event.scope.principal, event.scope.session_id)
        history = self._histories.setdefault(identity, [])
        if review := review_event(event, history, self._client, self._prompt, compactor=self._compactor):
            self.record_review(review, assistant)

    def record_review(self, review: StepReview, assistant: ModelAssistantMessage | None) -> None:
        with self._lock, self._report.open("a", encoding="utf-8") as sink:
            sink.write(review.model_dump_json() + "\n")
        if assistant is None or review.assessment is None or review.assessment.verdict != "fail":
            return
        identity = (review.scope.principal, review.scope.session_id)
        messages = tuple(self._template.format(feedback=issue) for issue in review.assessment.issues)
        self._feedback.setdefault(identity, []).append((assistant, messages))

    def loop_feedback(self, scope: ExecutionScope, exchange: ModelToolExchange) -> tuple[str, ...]:
        reviews = self._feedback.get((scope.principal, scope.session_id), ())
        return tuple(dict.fromkeys(
            text for assistant, messages in reviews if assistant == exchange.assistant for text in messages
        ))


def build_decision_extension(
    output: Path, read_trace: Callable[[ExecutionScope, int | None], InteractionTrace | None],
):
    settings = Settings.from_env()
    language = settings.prompt_language
    prompts = create_prompt_catalog(language)
    client = build_structured_model_client(settings.structured, settings.langsmith, prompts=prompts)
    if client is None:
        raise ValueError("Analysis feedback requires a structured model configuration")
    review = AnalysisLoopHook(output, client, PROMPTS[language], language,
                              compactor=AnalysisHistoryCompactor(client, language))
    capture = build_capture_observer(output, read_trace, prompts=prompts, after_capture=review.consume)
    seen: dict[str, set[tuple[str, int | str]]] = {}

    class Extension:
        loop_feedback = staticmethod(review.loop_feedback)

        @staticmethod
        def prepare(trace: InteractionTrace) -> None:
            committed = seen.setdefault(trace.turn_id, set())
            scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)
            if ("user", "initial") not in committed and trace.goal_round is None and trace.job_result is None:
                capture(UserMessageEvent(scope=scope, content=trace.messages[-1].content, source="user"))
                committed.add(("user", "initial"))
            steps = {record.step_no for record in trace.model_decisions if record.step_no is not None and record.consumed}
            supplements = {item.after_step for item in trace.steering}
            for step in sorted(steps | supplements):
                if step in steps and ("step", step) not in committed:
                    capture(StepEndEvent(scope=scope, step=step, revision=trace.revision))
                    committed.add(("step", step))
                for item in trace.steering:
                    key = ("steer", item.client_request_id)
                    if item.after_step == step and key not in committed:
                        capture(UserMessageEvent(scope=scope, content=item.text, source="steering"))
                        committed.add(key)

    return Extension()
