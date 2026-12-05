"""Child activations reserve and settle against the parent turn's shared deferred quota."""

from __future__ import annotations

from collections.abc import Callable

from personal_agent.application.delegation import ChildActivation, LocalAgentResult
from personal_agent.kernel.config_models import DeferredWorkConfig

from .deferred_journal import DeferredConversationJournal
from .deferred_runtime import DeferredConversation
from .models import LoopBudgetPolicy


class ChildWorkBudget:
    """Own the child allowance derived from the parent loop policy and deferred configuration."""

    def __init__(self, deferred: DeferredConversation, journal: DeferredConversationJournal,
                 config: DeferredWorkConfig, parent_policy: LoopBudgetPolicy, *,
                 output_keys: Callable[[tuple[str, ...]], tuple[str, ...]]) -> None:
        self._deferred = deferred
        self._journal = journal
        self._config = config
        self._output_keys = output_keys
        self._policy = parent_policy.model_copy(update={"max_total_tokens": config.child_tokens,
            "max_model_turns": config.child_steps, "max_agent_calls": 0})

    @property
    def policy(self) -> LoopBudgetPolicy:
        return self._policy

    def reserve(self, activation: ChildActivation) -> None:
        if not self._deferred.reserve(activation.parent, activation.activation_ref, tokens=self._config.child_tokens,
                steps=self._config.child_steps, child_ref=activation.child_ref,
                output_paths=self._output_keys(activation.output_paths)):
            raise PermissionError("任务的共享额度或写入授权不足。")

    def settle(self, activation: ChildActivation, result: LocalAgentResult) -> None:
        local = activation.session.protocol == "local"
        self._journal.settle_work(activation.parent, activation.activation_ref,
            tokens=result.tokens if local else self._config.child_tokens,
            steps=result.steps if local else self._config.child_steps)
