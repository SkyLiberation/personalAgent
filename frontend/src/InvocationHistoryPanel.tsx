import { useEffect, useState } from "react";
import { ConversationTurnError } from "./api";
import {
  fetchInvocationHistory,
  type HistoryBlock,
  type HistoryNode,
  type HistoryRelation,
  type InvocationHistory,
} from "./taskEvidenceApi";

const nodeLabels: Record<string, string> = {
  user: "原始用户消息",
  steer: "用户补充",
  goal_command: "目标指令",
  answer: "答复",
  assistant: "助手消息",
  result: "工具回执",
  summary: "摘要",
  placeholder: "答复占位",
  feedback: "反馈",
};
const visiblePageSize = 40;

function nodeLabel(node: HistoryNode) {
  const kind = nodeLabels[node.kind] ?? node.kind;
  return node.step_no === null ? kind : `${kind} · 第 ${node.step_no} 步`;
}

function describeError(error: unknown): string {
  if (error instanceof ConversationTurnError) {
    if (error.status === 401 || error.status === 403) return "查看模型历史需要诊断权限。";
    if (error.status === 404) return "此调用或历史节点不可查看。";
  }
  return "无法读取历史来源。";
}

type NodeLinks = { nodes: ReadonlyMap<string, HistoryNode>; select: (id: string) => void };

function References({ ids, nodes, select }: NodeLinks & { ids: string[] }) {
  return ids.length ? <ul className="evidence-links">
    {ids.map((id) => {
      const node = nodes.get(id);
      return <li key={id}><button className="evidence-link" type="button" onClick={() => select(id)}>
        {node && <>{nodeLabel(node)} · </>}<code>{id}</code>
      </button></li>;
    })}
  </ul> : <span className="evidence-meta">无</span>;
}

function NodeRelations({ relation, ...links }: NodeLinks & { relation: HistoryRelation }) {
  const { node } = relation;
  const pairs = [
    { label: "直接替换者", ids: relation.replaced_by ? [relation.replaced_by] : [] },
    { label: "从早到晚的替换链", ids: relation.chain },
    { label: "直接替换的节点", ids: relation.replaces },
    { label: "直接来源", ids: relation.source_refs },
    { label: "直接引用者", ids: relation.referenced_by },
  ];
  return <div className="evidence-relation">
    <p><strong>{nodeLabel(node)}</strong> · {node.active ? "当前有效" : "已被替换"}</p>
    <p><code>{node.id}</code>{node.call_id && <> · 调用 <code>{node.call_id}</code></>}</p>
    {relation.excerpt && <pre className="evidence-excerpt">{relation.excerpt}</pre>}
    <dl className="evidence-relations">
      {pairs.map(({ label, ids }) => <div key={label}>
        <dt>{label}</dt>
        <dd><References ids={ids} {...links} /></dd>
      </div>)}
    </dl>
  </div>;
}

function BlockList({ blocks, ...links }: NodeLinks & { blocks: HistoryBlock[] }) {
  const [limit, setLimit] = useState(visiblePageSize);
  return <>
    <ol className="evidence-list">
      {blocks.slice(0, limit).map((block, position) => <li key={`${block.section}/${block.index}/${block.part ?? ""}/${position}`}>
        <code>{block.section}[{block.index}]{block.part ? ` · ${block.part}` : ""}</code>
        {block.sources.length > 0 && <References ids={block.sources} {...links} />}
        {block.excerpt && <pre className="evidence-excerpt">{block.excerpt}</pre>}
      </li>)}
    </ol>
    {limit < blocks.length && <button type="button" className="secondary-button"
      onClick={() => setLimit((shown) => shown + visiblePageSize)}>显示更多区块</button>}
  </>;
}

type HistoryIdentity = { turnId: string; invocationId: string };

function HistoryDetails({ turnId, invocationId }: HistoryIdentity) {
  const [query, setQuery] = useState<{ node?: string; search?: string }>({});
  const [draft, setDraft] = useState("");
  const [view, setView] = useState<InvocationHistory>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    fetchInvocationHistory(turnId, invocationId, query, controller.signal).then((result) => {
      if (!controller.signal.aborted) setView(result);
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
  }, [turnId, invocationId, query]);

  const nodes = new Map(view?.nodes.map((node) => [node.id, node]));
  const select = (node: string) => setQuery((value) => ({ ...value, node: node || undefined }));
  const links = { nodes, select };
  return <div className="evidence-body">
    {loading && <p role="status">正在读取历史来源…</p>}
    {error && <p role="alert">{error}</p>}
    {view && <>
      <details>
        <summary>冻结请求与历史位置</summary>
        <p><code>{view.request_digest}</code></p>
        <ul className="evidence-links">
          {view.position.map(({ turn_id, revision }) =>
            <li key={turn_id}><code>{turn_id}</code> · 修订 {revision}</li>)}
        </ul>
      </details>
      {view.status !== "available" && <p role="alert">
        {view.status === "missing" ? "冻结请求原件缺失。" : "冻结请求原件与已登记指纹冲突。"}
      </p>}
      {view.status === "available" && <>
        <form className="evidence-actions" onSubmit={(event) => {
          event.preventDefault();
          setQuery((value) => ({ ...value, search: draft.trim() ? draft : undefined }));
        }}>
          <label>
            查找请求原文
            <input type="search" value={draft} maxLength={256} onChange={(event) => setDraft(event.target.value)} />
          </label>
          <button type="submit" className="secondary-button" disabled={loading || !(draft.trim() || query.search)}>查找</button>
        </form>
        {query.search && !loading && !error && <div className="evidence-matches">
          <strong>原文匹配 {view.matches.length} 项</strong>
          <BlockList key={query.search} blocks={view.matches} {...links} />
        </div>}
      </>}
      {view.nodes.length > 0 && <label>
        历史节点
        <select value={query.node ?? ""} onChange={(event) => select(event.target.value)} disabled={loading}>
          <option value="">选择节点</option>
          {[true, false].map((active) => <optgroup key={String(active)} label={active ? "有效节点" : "已被替换"}>
            {view.nodes.filter((node) => node.active === active).map((node) => <option key={node.id} value={node.id}>
              {nodeLabel(node)} · {node.id}
            </option>)}
          </optgroup>)}
        </select>
      </label>}
      {!loading && !error && view.relation && <NodeRelations relation={view.relation} {...links} />}
      {view.status === "available" && <div>
        <strong>请求区块</strong>
        {view.blocks.length ? <BlockList blocks={view.blocks} {...links} /> : <p>此调用没有可定位的历史区块。</p>}
      </div>}
    </>}
  </div>;
}

export function InvocationHistoryPanel(identity: HistoryIdentity) {
  const [open, setOpen] = useState(false);
  return <details className="evidence-panel" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>历史来源</summary>
    {open && <HistoryDetails {...identity} />}
  </details>;
}
