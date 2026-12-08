import { useEffect, useState } from "react";
import {
  fetchSessionSandboxMode,
  SandboxModeConflict,
  selectSessionSandboxMode,
  type SandboxModeChange,
  type SandboxModeView,
  type SandboxSelection,
} from "./sessionSandboxApi";

export function SessionSandboxChooser({ sessionId, observed }: { sessionId: string; observed: SandboxSelection | null }) {
  const [view, setView] = useState<SandboxModeView | null>();
  const [draft, setDraft] = useState<SandboxModeChange>();
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    void fetchSessionSandboxMode(sessionId, controller.signal).then((current) => {
      if (!controller.signal.aborted) setView(current);
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setLoadError(error.message);
    });
    return () => controller.abort();
  }, [sessionId]);

  if (!view) {
    return loadError ? <p className="conversation-observation-status" role="status">{loadError}</p> : null;
  }

  const current = observed && observed.revision > view.selection.revision ? observed : view.selection;
  const writable = view.maximum === "workspace-write";
  const effectiveMode = writable ? current.mode : "read-only";

  async function save() {
    if (!draft || saving) return;
    setSaving(true);
    setNotice("");
    try {
      setView(await selectSessionSandboxMode(sessionId, draft));
      setDraft(undefined);
      setNotice("沙箱模式已保存。");
    } catch (error) {
      if (error instanceof SandboxModeConflict) {
        setView(error.current);
        setDraft(undefined);
      }
      setNotice(error instanceof Error ? error.message : "无法保存沙箱模式。");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="session-sandbox" aria-label="会话沙箱">
      <form className="session-sandbox-controls" onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}>
        <label>沙箱模式
          <select value={draft?.mode ?? effectiveMode} disabled={saving || !writable} onChange={(event) => {
            const mode = event.target.value === "workspace-write" ? "workspace-write" : "read-only";
            setDraft(mode === effectiveMode ? undefined : {
              mode, expected_revision: draft?.expected_revision ?? current.revision,
            });
            setNotice("");
          }}>
            <option value="read-only">只读</option>
            {writable && <option value="workspace-write">允许修改工作区</option>}
          </select>
        </label>
        {writable && <button className="secondary-button" type="submit" disabled={saving || !draft}>
          {saving ? "保存中…" : "保存沙箱模式"}
        </button>}
      </form>
      {draft && <p className="session-sandbox-notice">切换会关闭空闲的持久 Bash，其中的变量会丢失。</p>}
      {notice && <p className="session-sandbox-notice" role="status">{notice}</p>}
    </section>
  );
}
