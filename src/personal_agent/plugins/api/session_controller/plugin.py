"""Web-only composition. The loop owns dispatch and session-data owns creation."""

from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.plugins.core.agent_loop.host.coordinator import AgentLoop
from personal_agent.plugins.core.session_data.identity import SessionIdentities
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData

from .controller import SessionController
from .host import WebSessionViews
from .lifecycle import SessionLifecycle
from .observation import SessionObserver
from .queries import SessionQueries


def session_controller(
    host: SessionHost,
    identities: SessionIdentities,
    history: ReadonlySessionData,
    views: WebSessionViews,
    loop: AgentLoop,
) -> SessionController:
    return SessionController(
        lifecycle=SessionLifecycle(host.authorize_web, identities),
        queries=SessionQueries(host.preflight_web, history, views.observation, views.outcomes),
        inputs=loop.inbox,
        turns=loop.inbox,
        observation=SessionObserver(host.preflight_web, views.observation),
    )


PLUGIN = Plugin(host_services=(WebSessionViews, session_controller))
