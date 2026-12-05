import {
  cloneElement,
  isValidElement,
  useEffect,
  useId,
  useRef,
  type ReactElement,
  type ReactNode,
} from "react";
import { AlertCircle, Loader2, X } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { RunStatus } from "../types";
import { HelpTip } from "./HelpTip";
import { fieldHelp } from "./fieldHelp";

const statuses: Record<RunStatus, string> = {
  draft: "待启动",
  waiting_dependencies: "等待上游",
  queued: "排队中",
  running: "运行中",
  pause_requested: "正在暂停",
  paused: "已暂停",
  cancel_requested: "正在取消",
  succeeded: "已完成",
  partial: "部分完成",
  failed: "失败",
  cancelled: "已取消",
  skipped: "已跳过",
};

export function Status({ value }: { value: RunStatus }) {
  return (
    <span className={`status status-${value}`}>
      <i />
      {statuses[value] ?? value}
    </span>
  );
}
export function ErrorNote({ message }: { message?: string | null }) {
  return message ? (
    <div role="alert" className="error-note">
      <AlertCircle size={16} />
      {message}
    </div>
  ) : null;
}
export function Loading() {
  return (
    <div className="loading">
      <Loader2 className="spin" size={20} />
      正在读取工作区…
    </div>
  );
}
export function Empty({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="empty">
      <span className="empty-glyph">◇</span>
      <h3>{title}</h3>
      {children && <p>{children}</p>}
    </div>
  );
}
export function Field({
  label,
  help,
  children,
}: {
  label: string;
  help?: string;
  children: ReactNode;
}) {
  const id = useId();
  help = help || fieldHelp[label];
  const labelId = id + "-label";
  const helpId = id + "-help";
  const control = isValidElement(children)
    ? cloneElement(
        children as ReactElement<{
          id?: string;
          "aria-labelledby"?: string;
          "aria-describedby"?: string;
        }>,
        {
          id: id + "-control",
          "aria-labelledby": labelId,
          "aria-describedby": help ? helpId : undefined,
        },
      )
    : children;
  return (
    <div className="field">
      <div className="field-heading">
        <label id={labelId} htmlFor={id + "-control"}>
          {label}
        </label>
        {help && <HelpTip label={label}>{help}</HelpTip>}
      </div>
      {control}
      {help && (
        <small id={helpId} className="help-description">
          {help}
        </small>
      )}
    </div>
  );
}
export function Modal({
  title,
  children,
  onClose,
  wide = false,
  side = false,
  dismissible = true,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  wide?: boolean;
  side?: boolean;
  dismissible?: boolean;
}) {
  const titleId = useId();
  const container = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = dismissible ? onClose : () => {};
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const node = container.current;
    const focusables = () =>
      Array.from(
        node?.querySelectorAll<HTMLElement>(
          "button, input, textarea, select, a[href]",
        ) ?? [],
      ).filter(
        (el) => !el.hasAttribute("disabled") && el.getClientRects().length > 0,
      );
    const available = focusables();
    (
      available.find((el) =>
        el.matches('input:not([type="hidden"]), textarea, select'),
      ) ?? available.find((el) => !el.classList.contains("help-tip-button"))
    )?.focus();
    const handle = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (
        Array.from(document.querySelectorAll('[role="dialog"]')).at(-1) !== node
      )
        return;
      if (event.key === "Escape") {
        event.preventDefault();
        closeRef.current();
      }
      if (event.key === "Tab") {
        const elements = focusables();
        const first = elements[0],
          last = elements[elements.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener("keydown", handle);
    return () => {
      document.removeEventListener("keydown", handle);
      previous?.focus();
    };
  }, []);
  return (
    <div
      className={"modal-backdrop" + (side ? " drawer-backdrop" : "")}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) closeRef.current();
      }}
    >
      <div
        ref={container}
        className={`modal ${wide ? "modal-wide" : ""} ${side ? "modal-drawer" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="modal-heading">
          <h2 id={titleId}>{title}</h2>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭"
            disabled={!dismissible}
            onClick={onClose}
          >
            <X size={19} />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
export function Markdown({ content }: { content: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children, ...props }) => (
            <a {...props} target="_blank" rel="noreferrer">
              {children}
            </a>
          ),
          img: ({ alt }) => <span>[图片：{alt || "外部图片未自动加载"}]</span>,
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
export function DateText({ value }: { value: number }) {
  return (
    <>
      {new Date(value * 1000).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      })}
    </>
  );
}
