"""Opt-in analysis feedback for the evaluation Web process."""

import os
from pathlib import Path
from threading import Lock

from evals.data_analysis_history import AnalysisHistoryCompactor, ReviewHistoryEntry
from evals.data_analysis_verifier import (
    PROMPTS,
    REVIEWS_FILE,
    CapturedToolStep,
    ReviewPrompt,
    StepReview,
    review_event,
)
from evals.data_analysis_verifier import (
    build_observer as build_capture_observer,
)
from personal_agent.application.conversation.agent_events import DecisionExtension
from personal_agent.application.conversation.session_events import UserMessageEvent
from personal_agent.capabilities.contracts.model import StructuredModelClient
from personal_agent.orchestration.standalone_models import build_structured_model_client
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.conversation_tools import Plugin, PluginContribution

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
        self._feedback: dict[tuple[ExecutionScope, int], tuple[str, ...]] = {}

    def consume(self, event: UserMessageEvent | CapturedToolStep) -> None:
        identity = (event.scope.principal, event.scope.session_id)
        history = self._histories.setdefault(identity, [])
        if review := review_event(event, history, self._client, self._prompt, compactor=self._compactor):
            self.record_review(review)

    def record_review(self, review: StepReview) -> None:
        with self._lock, self._report.open("a", encoding="utf-8") as sink:
            sink.write(review.model_dump_json() + "\n")
        if review.assessment is None or review.assessment.verdict != "fail":
            return
        messages = tuple(self._template.format(feedback=issue) for issue in review.assessment.issues)
        self._feedback[review.scope, review.step] = tuple(dict.fromkeys(messages))

    def feedback(self, scope: ExecutionScope, step: int) -> tuple[str, ...]:
        return self._feedback.get((scope, step), ())


def analysis_review(settings: Settings, prompts: PromptCatalog) -> AnalysisLoopHook:
    output = Path(os.environ["PERSONAL_AGENT_EVAL_OUTPUT"])
    language = settings.prompt_language
    client = build_structured_model_client(settings.structured, settings.langsmith, prompts=prompts)
    if client is None:
        raise ValueError("Analysis feedback requires a structured model configuration")
    return AnalysisLoopHook(output, client, PROMPTS[language], language,
                              compactor=AnalysisHistoryCompactor(client, language))


def contribute(review: AnalysisLoopHook) -> PluginContribution:
    capture = build_capture_observer(Path(os.environ["PERSONAL_AGENT_EVAL_OUTPUT"]), after_capture=review.consume)
    return PluginContribution(hooks=(DecisionExtension(consume=capture, feedback=review.feedback),))


plugin = Plugin(contribute, services=(analysis_review,))
