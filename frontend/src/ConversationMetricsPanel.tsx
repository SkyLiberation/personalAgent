import { useEffect, useState } from "react";
import { fetchConversationMetrics, fetchSessionMetrics, type ConversationMetrics, type SessionMetrics } from "./api";

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 2 });
const auditLabels = { available: "可读", unauthorized: "无权限", unavailable: "暂不可用" };

function display(value: number | null, unit: string, status: string) {
  if (value === null) return status === "unavailable" ? "不可用" : "未知";
  if (unit === "ratio") return percent.format(value);
  if (unit === "count") return number.format(value);
  return `${number.format(value)} ${unit === "chars" ? "字符" : unit}`;
}

export function ConversationMetricsPanel({ turn, session }: { turn: string; session: string }) {
  const [open, setOpen] = useState(false);
  const [scope, setScope] = useState("turn");
  const [steps, setSteps] = useState<number[]>([]);
  const [revision, refresh] = useState(0);
  const [view, setView] = useState<ConversationMetrics | SessionMetrics>();
  const [error, setError] = useState(false);
  useEffect(() => {
    if (!open) return;
    const abort = new AbortController();
    setView(undefined);
    setError(false);
    const query = scope === "session" ? fetchSessionMetrics(session, abort.signal)
      : fetchConversationMetrics(turn, scope === "turn" ? null : Number(scope), abort.signal);
    query.then((result) => {
      if (abort.signal.aborted) return;
      setView(result);
      if (scope === "turn" && "snapshot" in result)
        setSteps(result.snapshot.model_calls.flatMap(c => c.step_no === null ? [] : [c.step_no]));
    }).catch(() => { if (!abort.signal.aborted) setError(true); });
    return () => abort.abort();
  }, [turn, session, scope, open, revision]);

  return <details className="plan-panel" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>运行指标</summary>
    {open && <>
      <label>查看范围 <select value={scope} onChange={e => setScope(e.target.value)}>
        <option value="session">整段会话</option>
        <option value="turn">整轮</option>
        {steps.map(n => <option key={n} value={n}>第 {n} 步</option>)}
      </select></label>{" "}
      <button type="button" onClick={() => refresh(n => n + 1)}>刷新</button>
      {error ? <p role="alert">无法读取运行指标。</p> : !view ? <p>正在读取指标…</p> : <>
        {"snapshot" in view ? <p>修订 {view.snapshot.trace_revision} · 工具审计{auditLabels[view.snapshot.audit_status]}</p>
          : <p>已读取 {view.turns.length} 轮 · 工具审计{[...new Set(view.turns.map(t => auditLabels[t.audit_status]))].join("、")}</p>}
        <table><thead><tr><th>指标</th><th>值</th><th>样本覆盖</th></tr></thead><tbody>
          {view.metrics.map(m => <tr key={m.key + "/" + (m.dimension ?? "")}>
            <td>{m.label}{m.dimension && ` · ${m.dimension}`}</td>
            <td>{display(m.value, m.unit, m.status)}</td><td>{m.observed} / {m.eligible}
              {m.uncovered_calls > 0 && `，另有 ${m.uncovered_calls} 次调用缺少记录`}
              {m.uncovered_sources > 0 && `，另有 ${m.uncovered_sources} 个数据来源未覆盖`}</td>
          </tr>)}
        </tbody></table>
        {"snapshot" in view && <details><summary>模型与工具尝试</summary>
          {view.snapshot.model_calls.map(c => <div key={c.invocation_id}>
            <strong>{c.step_no === null ? "轮次级调用" : `第 ${c.step_no} 步`} · {c.operation}</strong>
            {c.attempts.map(a => <p key={a.lifecycle.attempt_id}><code>{a.lifecycle.attempt_id}</code>{" "}
              {a.lifecycle.dispatched ? "已派发" : "派发未知"} · {({
                available: "原件已校验", missing: "原件缺失", corrupt: "原件校验失败",
                unavailable: "原件暂不可读", not_received: "尚无收件记录",
              })[a.original_status]}
              {a.lifecycle.transport_error && ` · 传输错误 ${a.lifecycle.transport_error}`}
              {a.lifecycle.decode_status && ` · 解码 ${a.lifecycle.decode_status}`}
              {" · 用量 "}{display(a.usage.total_tokens, "tokens", "")}{" · 耗时 "}{display(a.lifecycle.elapsed_ms, "ms", "")}
              {a.lifecycle.caller_timed_out && " · 调用方超时"}</p>)}
          </div>)}
          {view.snapshot.tool_steps.flatMap(s => s.calls.map(c => <p key={s.step_no + "/" + c.call_id}>
            第 {s.step_no} 步 · {c.model_tool_name ?? c.call_id} · 执行 {c.gateway.attempts ?? "未知"} 次 · {c.gateway.status}
            {" · 后续请求 "}{c.next_request.status}
          </p>))}
          {view.snapshot.audit_rows.flatMap(r => r.physical_attempts.map(a => <p key={a.attempt_id}>
            {r.tool_name} · <code>{a.attempt_id}</code> · {display(a.duration_ms, "ms", "")}
            {a.caller_timed_out_at && " · 调用方超时"}
          </p>))}
        </details>}
      </>}
    </>}
  </details>;
}
