"""History text shared by compaction, request assembly and provider serialization."""

from personal_agent.kernel.contracts.prompt import PromptSpec

HISTORY_RESULT_LOCATIONS_TEXT = PromptSpec('conversation.history.result_locations', 'v3-inline-result-locations-en.1', """## Original locations of compacted tool results

{locations}""")

CONTEXT_HISTORY_DELIVERED_TEXT = 'Includes the recorded delivery.'

CONTEXT_HISTORY_PARTIAL_TEXT = 'The covered range contains no delivery record.'

HISTORY_SOURCE_INVALID_TEXT = 'The original source or principal for the history summary is no longer valid.'

REJECTED_OUTPUT_EXCERPT_TEXT = PromptSpec('conversation.rejected_output_excerpt', '2026-12-05.en.v1', """The following data is an excerpt from the last rejected proposal. Follow the feedback above.

{excerpt}""")
