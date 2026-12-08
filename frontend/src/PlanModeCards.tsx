import {useState} from "react";
import type {PlanModeView, PlanReview, PlanReviewDecision, TodoSnapshot} from "./api";
import {MarkdownAnswer} from "./ConversationMessageBody";

const DECISION_LABEL = {approve: "已批准", revise: "已要求修改", cancel: "已终止"} as const;
const TODO_STATUS = {pending: "待开始", in_progress: "进行中", completed: "已完成"} as const;

export function PlanReviewCard({plan, submitting, error, onDecide}: {
  plan: PlanReview;
  submitting: boolean;
  error: string;
  onDecide: (decision: PlanReviewDecision, feedback?: string) => void;
}) {
  const [showFeedback, setShowFeedback] = useState(false);
  const [feedback, setFeedback] = useState("");

  return <section className="plan-review-card input-inbox" aria-label="待审阅方案">
    <strong>待审阅方案 · 第 {plan.revision} 版</strong>
    <MarkdownAnswer text={plan.markdown} />
    {showFeedback && <label className="plan-review-feedback">
      修改意见
      <textarea value={feedback} disabled={submitting} maxLength={20000} rows={3}
        onChange={(event) => setFeedback(event.target.value)} />
    </label>}
    {error && <p role="alert">{error}</p>}
    <div className="plan-review-actions">
      <button type="button" disabled={submitting} onClick={() => onDecide("approve")}>批准方案</button>
      {showFeedback
        ? <button type="button" className="secondary-button" disabled={submitting || !feedback.trim()}
            onClick={() => onDecide("revise", feedback)}>提交修改意见</button>
        : <button type="button" className="secondary-button" disabled={submitting}
            onClick={() => setShowFeedback(true)}>要求修改</button>}
      <button type="button" className="secondary-button" disabled={submitting}
        onClick={() => onDecide("cancel")}>终止任务</button>
    </div>
  </section>;
}

export function PlanReviewHistory({mode}: {mode: PlanModeView}) {
  const reviewed = mode.reviews.flatMap((review) => {
    const decision = mode.decisions.find((item) => item.revision === review.revision);
    return decision ? [{review, decision}] : [];
  });
  if (!reviewed.length) return null;
  return <details className="plan-panel">
    <summary>方案审阅记录（{reviewed.length} 版）</summary>
    {reviewed.map(({review, decision}) => <details key={review.revision} className="plan-history-version">
      <summary>第 {review.revision} 版 · {DECISION_LABEL[decision.decision]}</summary>
      <MarkdownAnswer text={review.markdown} />
      {decision.feedback !== null && <p className="plan-review-note">修改意见：{decision.feedback}</p>}
    </details>)}
  </details>;
}

export function TodoProgress({todo}: {todo: TodoSnapshot}) {
  return <section className="todo-progress plan-panel" aria-label="任务进度">
    <strong>任务进度</strong>
    {todo.items.length ? <ul>
      {todo.items.map((item) => <li key={item.item_id}>
        <span>{item.content}</span>
        <small className={`todo-status todo-status-${item.status}`}>{TODO_STATUS[item.status]}</small>
      </li>)}
    </ul> : <p>清单已清空。</p>}
  </section>;
}
