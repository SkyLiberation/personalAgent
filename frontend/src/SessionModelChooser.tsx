import { useEffect, useState } from "react";
import {
  fetchSessionModel,
  selectSessionModel,
  SessionModelConflict,
  type ModelRouteOption,
  type ModelSelection,
  type SessionModelView,
} from "./sessionModelApi";

function routeKey(route: Pick<ModelSelection, "route_id" | "model_id">): string {
  return JSON.stringify([route.route_id, route.model_id]);
}

function modelLabel(route: Pick<ModelSelection, "route_id" | "model_id">, option?: ModelRouteOption): string {
  const label = option?.label ?? route.route_id;
  return label === route.model_id ? label : `${label} · ${route.model_id}`;
}

export function SessionModelChooser({ sessionId, refreshVersion }: { sessionId: string; refreshVersion: number }) {
  const [view, setView] = useState<SessionModelView>();
  const [draft, setDraft] = useState<{ revision: number; selection: ModelSelection }>();
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    if (saving) return;
    const controller = new AbortController();
    // One tool or model transition can publish several adjacent session commits.
    const timer = window.setTimeout(() => {
      void fetchSessionModel(sessionId, controller.signal).then((current) => {
        if (controller.signal.aborted) return;
        setView((previous) => previous && previous.revision > current.revision ? previous : current);
        setLoadError("");
      }).catch((error: Error) => {
        if (!controller.signal.aborted) setLoadError(error.message);
      });
    }, 100);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [sessionId, refreshVersion, saving]);

  if (!view) {
    return <p className="conversation-observation-status" role="status">{loadError || "正在读取会话模型。"}</p>;
  }

  const options = new Map(view.options.map((option) => [routeKey(option), option]));
  const choice = draft?.selection ?? view.next_selection;
  const choiceKey = routeKey(choice);
  const chosenOption = options.get(choiceKey);
  const savedChoice = view.next_selection;
  const revision = view.revision;
  const different = choiceKey !== routeKey(savedChoice) || choice.explicit_effort !== savedChoice.explicit_effort;
  const validEffort = choice.explicit_effort === null || chosenOption?.efforts.includes(choice.explicit_effort);

  function describe(selection: ModelSelection, effort = selection.explicit_effort): string {
    const name = modelLabel(selection, options.get(routeKey(selection)));
    return effort ? `${name} · ${effort}` : name;
  }

  function edit(selection: ModelSelection) {
    setDraft({ revision: draft?.revision ?? revision, selection });
    setNotice("");
  }

  async function save() {
    if (!draft || !different || !chosenOption || !validEffort || saving || loadError) return;
    setSaving(true);
    setNotice("");
    try {
      setView(await selectSessionModel(sessionId, { expected_revision: draft.revision, selection: draft.selection }));
      setDraft(undefined);
      setNotice("模型选择已保存。");
    } catch (error) {
      if (error instanceof SessionModelConflict) {
        setView(error.current);
        setDraft(undefined);
      }
      setNotice(error instanceof Error ? error.message : "无法保存模型选择。");
    } finally {
      setSaving(false);
    }
  }

  const step = view.current_step;
  const dispatched = view.last_dispatched;
  return (
    <section className="session-model" aria-label="会话模型">
      <dl className="session-model-facts" aria-live="polite">
        <div><dt>下步选择</dt><dd>{describe(savedChoice)}</dd></div>
        <div><dt>当前步骤绑定</dt><dd>{step ? `步骤 ${step.step_no} · ${describe(step.selection)}` : "暂无"}</dd></div>
        <div><dt>最近已派发</dt><dd>{dispatched
          ? `步骤 ${dispatched.step_no} · ${describe(dispatched.route, dispatched.route.effective_effort)}` : "暂无"}</dd></div>
      </dl>
      {loadError && <p className="session-model-notice" role="status">{loadError}</p>}
      <details>
        <summary>选择模型</summary>
        {view.options.length ? <form className="session-model-controls" onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}>
          <label>模型
            <select value={choiceKey} disabled={saving || Boolean(loadError)} onChange={(event) => {
              const selected = options.get(event.target.value);
              if (selected) edit({ route_id: selected.route_id, model_id: selected.model_id, explicit_effort: null });
            }}>
              {!chosenOption && <option value={choiceKey} disabled>{modelLabel(choice)}（当前不可选）</option>}
              {view.options.map((option) => <option key={routeKey(option)} value={routeKey(option)}>
                {modelLabel(option, option)}
              </option>)}
            </select>
          </label>
          <label>推理档位
            <select value={choice.explicit_effort ?? ""} onChange={(event) => edit({
              ...choice, explicit_effort: event.target.value || null,
            })} disabled={saving || Boolean(loadError) || !chosenOption?.efforts.length}>
              <option value="">使用模型默认档位</option>
              {!validEffort && choice.explicit_effort && <option value={choice.explicit_effort} disabled>
                {choice.explicit_effort}（当前不可选）
              </option>}
              {chosenOption?.efforts.map((effort) => <option key={effort} value={effort}>{effort}</option>)}
            </select>
          </label>
          <button className="secondary-button" type="submit"
            disabled={saving || Boolean(loadError) || !draft || !different || !chosenOption || !validEffort}>
            {saving ? "保存中…" : "保存模型选择"}
          </button>
        </form> : <p className="session-model-notice">当前没有可选模型。</p>}
        {notice && <p className="session-model-notice" role="status">{notice}</p>}
      </details>
    </section>
  );
}
