import type { ObservedTurn } from "./api";

export function describeTurnActivity({activity, disposition}: Pick<ObservedTurn, "activity" | "disposition">) {
  if (activity.state === "finished") {
    const label = disposition === "failed" ? "出错" : disposition === "answer" ? "已答复" : "已结束";
    return {label, details: [], tone: disposition === "failed" ? "error" : "finished"};
  }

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

  if (activity.state === "approval") return {label: "需要你确认", details, tone: "approval"};
  if (activity.state === "waiting_results") return {label: "等待后台作业", details, tone: "waiting"};
  return {label: details[0] ?? "暂无活动记录", details: details.slice(1), tone: "waiting"};
}
