import type { ObservedTurn } from "./api";

export function describeTurnActivity({activity, disposition, failure, model_retry}:
  Pick<ObservedTurn, "activity" | "disposition" | "failure" | "model_retry">) {
  if (activity.state === "finished") {
    if (failure?.reason_code === "turn_stopped") return {label: "已停止", details: [], tone: "finished"};
    const label = disposition === "failed" ? "出错" : disposition === "answer" ? "已答复" : "已结束";
    return {label, details: [], tone: disposition === "failed" ? "error" : "finished"};
  }
  if (model_retry) return {label: "等待模型重试", tone: "waiting",
    details: [`最早重试时间 ${new Date(model_retry.retry_at).toLocaleString("zh-CN")}`]};

  const details: string[] = [];
  if (activity.active.some((operation) => operation.kind === "model_waiting")) {
    details.push("已发出模型请求，尚无回执");
  }
  if (activity.active.some((operation) => operation.kind === "model_preparing")) {
    details.push("已登记本步模型请求，尚未派发");
  }
  const tools = activity.active.filter((operation) => operation.kind === "tool_processing");
  if (tools.length === 1) {
    details.push(`已接手「${tools[0].name}」，等待结果`);
  } else if (tools.length > 1) {
    details.push(`已接手 ${tools.length} 个工具调用，等待结果`);
  }

  if (activity.state === "waiting_user") {
    const label = disposition === "question_required" ? "等待你回答"
      : disposition === "plan_ready" ? "等待你审阅方案" : "等待你审批操作";
    return {label, details, tone: "approval"};
  }
  if (activity.state === "waiting_results") return {label: "等待后台作业", details, tone: "waiting"};
  return {label: details[0] ?? "暂无活动记录", details: details.slice(1), tone: "waiting"};
}
