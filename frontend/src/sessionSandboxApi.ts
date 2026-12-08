import { conversationRequest, ConversationTurnError } from "./api";

export type SandboxMode = "read-only" | "workspace-write";

export type SandboxSelection = {
  mode: SandboxMode;
  revision: number;
};

export type SandboxModeChange = {
  mode: SandboxMode;
  expected_revision: number;
};

export type SandboxModeView = {
  selection: SandboxSelection;
  maximum: SandboxMode;
};

const sandboxPath = (sessionId: string) => `/api/conversation/sessions/${encodeURIComponent(sessionId)}/sandbox-mode`;

export async function fetchSessionSandboxMode(sessionId: string, signal: AbortSignal): Promise<SandboxModeView | null> {
  try {
    return await conversationRequest(sandboxPath(sessionId), { signal });
  } catch (error) {
    if (error instanceof ConversationTurnError && error.status === 404) return null;
    throw error;
  }
}

export class SandboxModeConflict extends Error {
  constructor(readonly current: SandboxModeView, message: string) {
    super(message);
  }
}

export async function selectSessionSandboxMode(sessionId: string, change: SandboxModeChange): Promise<SandboxModeView> {
  try {
    return await conversationRequest(sandboxPath(sessionId), { method: "PUT", body: JSON.stringify(change) });
  } catch (error) {
    if (error instanceof ConversationTurnError && error.status === 409) {
      const detail = error.detail;
      if (detail && typeof detail === "object" && "code" in detail && detail.code === "sandbox_mode_conflict"
          && "current" in detail) {
        throw new SandboxModeConflict(detail.current as SandboxModeView, error.message);
      }
    }
    throw error;
  }
}
