import { conversationRequest, ConversationTurnError } from "./api";

export type ModelSelection = {
  route_id: string;
  model_id: string;
  explicit_effort: string | null;
};

export type ModelRouteOption = Pick<ModelSelection, "route_id" | "model_id"> & {
  label: string;
  efforts: string[];
};

export type SessionModelView = {
  revision: number;
  options: ModelRouteOption[];
  selection: ModelSelection | null;
  next_selection: ModelSelection;
  current_step: { step_no: number; selection: ModelSelection } | null;
  last_dispatched: {
    step_no: number;
    invocation_id: string;
    attempt_id: string;
    route: ModelSelection & {
      effective_effort: string | null;
      effort_source: string;
      version: string;
      transport_id: string;
    };
  } | null;
};

type SessionModelUpdate = {
  expected_revision: number;
  selection: ModelSelection;
};

const modelPath = (sessionId: string) => `/api/conversation/sessions/${encodeURIComponent(sessionId)}/model`;

export function fetchSessionModel(sessionId: string, signal: AbortSignal): Promise<SessionModelView> {
  return conversationRequest(modelPath(sessionId), { signal });
}

export class SessionModelConflict extends Error {
  constructor(readonly current: SessionModelView, message: string) {
    super(message);
  }
}

export async function selectSessionModel(sessionId: string, update: SessionModelUpdate): Promise<SessionModelView> {
  try {
    return await conversationRequest(modelPath(sessionId), { method: "PUT", body: JSON.stringify(update) });
  } catch (error) {
    if (error instanceof ConversationTurnError && error.status === 409) {
      const detail = error.detail;
      if (detail && typeof detail === "object" && "code" in detail && detail.code === "session_model_conflict"
          && "current" in detail) {
        throw new SessionModelConflict(detail.current as SessionModelView, error.message);
      }
    }
    throw error;
  }
}
