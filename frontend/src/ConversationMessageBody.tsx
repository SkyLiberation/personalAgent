import type { ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ConversationVisibleMessage } from "./api";

export function MarkdownAnswer({ text }: { text: string }) {
  return <div className="markdown-body">
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={{
      a: ({ node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
    }}>{text}</ReactMarkdown>
  </div>;
}

export function ConversationMessageBody({ message, renderAnswer }: {
  message: ConversationVisibleMessage;
  renderAnswer?: (text: string) => ReactNode;
}) {
  const { kind, text, source } = message;
  const sourceAttributes = { "data-message-slot": source.slot, "data-message-turn": source.turn_id };
  if (kind === "answer" || kind === "notice") {
    return <div {...sourceAttributes}>
      {renderAnswer ? renderAnswer(text) : <MarkdownAnswer text={text} />}
    </div>;
  }
  return <p {...sourceAttributes} className="evidence-text">
    {kind === "supplement" && <><strong>补充指令</strong>{" "}</>}
    {kind === "question_reply" && <><strong>你的回答</strong>{" "}</>}
    {text}
  </p>;
}

export function isTurnInputMessage(message: ConversationVisibleMessage): boolean {
  return message.kind === "request" || message.kind === "supplement";
}
