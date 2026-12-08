import {useState} from "react";
import {answerUserQuestion, decideApproval, type PendingInteraction} from "./api";
import {PlanReviewCard} from "./PlanModeCards";

export function PendingInteractionCard({sessionId, turnId, request}: {
  sessionId: string; turnId: string; request: PendingInteraction;
}) {
  const [answer, setAnswer] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  async function submit(write: () => Promise<void>) {
    if (submitting) return;
    setSubmitting(true);
    setError("");
    try {
      await write();
      // The committed session revision removes this request, including in other tabs.
    } catch (cause) {
      setSubmitting(false);
      setError(cause instanceof Error ? cause.message : "提交失败，请重试。");
    }
  }

  if (request.type === "user-questions/request") {
    if (request.intent === "plan-review") {
      const {plan_id, revision} = request.plan;
      return <PlanReviewCard plan={request.plan} submitting={submitting} error={error} onDecide={(decision, feedback) =>
        void submit(() => answerUserQuestion(sessionId, turnId, request.request_id, {plan_id, revision, decision, feedback}))} />;
    }
    return <form className="plan-review-card input-inbox" onSubmit={(event) => {
      event.preventDefault();
      if (answer.trim()) void submit(() => answerUserQuestion(sessionId, turnId, request.request_id, {answer}));
    }}>
      <label className="plan-review-feedback">{request.question}
        <textarea value={answer} maxLength={32000} disabled={submitting} rows={3} onChange={(event) => setAnswer(event.target.value)} />
      </label>
      {error && <p role="alert">{error}</p>}
      <div className="plan-review-actions">
        <button type="submit" disabled={submitting || !answer.trim()}>提交回答</button>
      </div>
    </form>;
  }

  const {details} = request;
  const decide = (decision: "approve" | "reject") => submit(() =>
    decideApproval(sessionId, turnId, request.request_id, request.command_digest, decision));
  return <section className="plan-review-card input-inbox" aria-label="待审批操作">
    <strong>{request.reason}</strong>
    {details.kind === "workspace"
      ? <ol>{details.changes.map((change, index) => <li key={index}>
          {change.kind === "create_directory" ? "创建目录 " + change.path : "将 " + change.source + " 移到 " + change.destination}
        </li>)}</ol>
      : <div>
          <p>服务 <code>{details.server_id}</code> · 工具 <code>{details.tool_name}</code></p>
          <pre aria-label="本次调用参数">{JSON.stringify(details.arguments, null, 2)}</pre>
        </div>}
    {error && <p role="alert">{error}</p>}
    <div className="plan-review-actions">
      <button type="button" disabled={submitting} onClick={() => void decide("approve")}>批准本次操作</button>
      <button type="button" disabled={submitting} className="secondary-button"
        onClick={() => void decide("reject")}>拒绝本次操作</button>
    </div>
  </section>;
}
