import { useEffect, useState } from "react";
import { ConversationTurnError, downloadConversationResource, type ConversationResource } from "./api";
import { ConversationMetricsPanel } from "./ConversationMetricsPanel";
import { ConversationMessageBody } from "./ConversationMessageBody";
import { fetchTaskOutcome, type TaskEntry, type TaskOutcome, type TaskSource } from "./taskEvidenceApi";

type TaskIdentity = { sessionId: string; turnId: string; observedSeq?: number };

function describeError(error: unknown): { message: string; expired: boolean } {
  if (error instanceof ConversationTurnError) {
    if (error.status === 409) {
      const detail = error.detail;
      if (detail && typeof detail === "object" && "code" in detail && detail.code === "task_watermark_expired") {
        return { message: "任务的查看位置已过期，请刷新。", expired: true };
      }
      return { message: "任务的已提交记录无法核对。", expired: false };
    }
    if (error.status === 401 || error.status === 403) return { message: "没有权限查看这项任务。", expired: false };
    if (error.status === 404) return { message: "这项任务不可用。", expired: false };
  }
  return { message: "无法读取任务详情。", expired: false };
}

function Source({ source }: { source: TaskSource }) {
  return <small className="evidence-meta">
    会话提交 {source.seq} · <a href={`#turn-${encodeURIComponent(source.turn_id)}`}>来源轮次</a>
    {source.revision !== null && <> · 修订 {source.revision}</>}
  </small>;
}

function DeliveredFiles({ files }: { files: ConversationResource[] }) {
  const [error, setError] = useState(false);
  if (!files.length) return null;
  return <div>
    <strong>交付物</strong>
    <ul className="evidence-links">
      {files.map((file) => <li key={file.download_url}>
        <button type="button" className="evidence-link" onClick={() => {
          setError(false);
          void downloadConversationResource(file).catch(() => setError(true));
        }}>下载 {file.resource.filename}</button>
      </li>)}
    </ul>
    {error && <p role="alert">无法下载这一修订的交付物。</p>}
  </div>;
}

const workResults: Record<string, string> = {
  succeeded: "执行成功",
  failed: "执行失败",
  cancelled: "已取消",
  timed_out: "执行超时",
  unknown: "结果未知",
  blocked: "执行受阻",
};

function Entry({ item, sessionId, showMetrics }: {
  item: TaskEntry; sessionId: string; showMetrics: boolean;
}) {
  if (item.kind === "supplement") return <>
    <strong>接入的补充 · 第 {item.after_step + 1} 步前</strong>
    <p className="evidence-text">{item.text}</p>
    <Source source={item.source} />
  </>;

  if (item.kind === "work") {
    const name = item.work.kind === "job" ? "后台作业" : "子智能体";
    const phase = item.state === "received" ? "已收到回执" : "已领取回执";
    return <>
      <strong>{name}{phase}</strong>
      <p className="evidence-text">{workResults[item.status] ?? item.status}{item.summary ? ` · ${item.summary}` : ""}</p>
      {item.consumer_turn_id && <p>
        <a href={`#turn-${encodeURIComponent(item.consumer_turn_id)}`}>
          {item.step_no === null ? "领取轮次" : `领取步骤：第 ${item.step_no} 步`}
        </a>
      </p>}
      <Source source={item.source} />
    </>;
  }

  if (item.kind === "message") return <>
    <ConversationMessageBody message={item.message} />
    <Source source={item.message.source} />
  </>;
  const { turn, phase } = item;
  const title = turn.job_result_origin_turn_id ? "后台回报"
    : turn.goal_round ? `Goal 第 ${turn.goal_round.round_number} 轮` : `第 ${turn.number} 轮`;
  const status = {
    started: "已开始",
    waiting: turn.activity.state === "waiting_user" ? "等待你回应" : "等待结果",
    delivered: turn.disposition === "failed" ? "已记录失败" : "已提交答复",
  }[phase];
  return <>
    <strong>{title} · {status}</strong>
    <DeliveredFiles files={turn.resources} />
    <Source source={item.source} />
    {showMetrics && <ConversationMetricsPanel turn={turn.turn_id} session={sessionId}
      traceRevision={turn.revision} closedSteps={turn.closed_steps} />}
  </>;
}

function TaskDetails({ sessionId, turnId, observedSeq }: TaskIdentity) {
  const [request, setRequest] = useState<{ previous?: TaskOutcome }>({});
  const [view, setView] = useState<TaskOutcome>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ReturnType<typeof describeError>>();

  useEffect(() => {
    const controller = new AbortController();
    const previous = request.previous;
    setLoading(true);
    setError(undefined);
    if (!previous) setView(undefined);
    fetchTaskOutcome(sessionId, turnId, previous?.next ?? undefined, controller.signal).then((page) => {
      if (controller.signal.aborted) return;
      if (previous && (page.cursor !== previous.cursor || page.as_of_seq !== previous.as_of_seq)) {
        setError({ message: "任务的查看位置已变化，请刷新。", expired: true });
      } else {
        setView(previous ? { ...page, items: [...previous.items, ...page.items] } : page);
      }
    }).catch((failure: unknown) => {
      if (controller.signal.aborted) return;
      if (failure instanceof ConversationTurnError && (failure.status === 401 || failure.status === 403)) {
        setView(undefined);
      }
      setError(describeError(failure));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [request, sessionId, turnId]);

  const hasUpdate = view && observedSeq !== undefined && observedSeq > view.as_of_seq;
  const finalTurnPositions = new Map<string, number>();
  view?.items.forEach((item, index) => {
    if (item.kind === "turn") finalTurnPositions.set(item.turn.turn_id, index);
  });
  return <div className="evidence-body">
    <div className="evidence-actions">
      {hasUpdate && <small role="status">会话有新的记录。</small>}
      <button type="button" className="secondary-button" onClick={() => setRequest({})} disabled={loading}>刷新任务</button>
    </div>
    {error && <p role="alert">{error.message}</p>}
    {loading && <p role="status">正在读取任务详情…</p>}
    {view && <>
      <div>
        <strong>原始请求</strong>
        <p className="evidence-text">{view.request.text}</p>
        <Source source={view.request.source} />
      </div>
      <ol className="evidence-list">
        {view.items.map((item, index) =>
          <li key={`${item.source.seq}/${item.source.ordinal}/${item.source.item_no}`}><Entry item={item} sessionId={sessionId}
            showMetrics={item.kind === "turn" && finalTurnPositions.get(item.turn.turn_id) === index} /></li>)}
      </ol>
      {view.next && !error?.expired && <button type="button" className="secondary-button" disabled={loading}
        onClick={() => setRequest({ previous: view })}>加载更多</button>}
    </>}
  </div>;
}

export function TaskOutcomePanel(identity: TaskIdentity) {
  const [open, setOpen] = useState(false);
  return <details className="evidence-panel" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>查看任务</summary>
    {open && <TaskDetails {...identity} />}
  </details>;
}
