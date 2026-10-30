import { useState } from "react";
import { Check, Copy } from "lucide-react";

export function TaskCode({ code }: { code: string | null }) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(false);
  if (!code) return null;
  return (
    <span className="task-code-shell">
      <button
        className="task-code-copy"
        aria-label={"复制任务编号 " + code}
        onClick={() =>
          void navigator.clipboard.writeText(code).then(
            () => {
              setCopied(true);
              setError(false);
            },
            () => setError(true),
          )
        }
      >
        <span>{code}</span>
        {copied ? <Check size={11} /> : <Copy size={11} />}
      </button>
      {error && <small role="status">无法复制，请选中编号复制</small>}
    </span>
  );
}
export function matchesTask(
  task: { title: string; task_code: string | null },
  search: string,
) {
  const term = search.trim().toLowerCase();
  return (
    !term ||
    task.title.toLowerCase().includes(term) ||
    (task.task_code ?? "").toLowerCase().includes(term)
  );
}
