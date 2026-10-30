import {
  forwardRef,
  useId,
  useImperativeHandle,
  useRef,
  useState,
  type ComponentProps,
} from "react";
import { createPortal } from "react-dom";
import { MarkdownEditor } from "../components/MarkdownEditor";
import { useQuery } from "../hooks";
import type { Agent, Channel, Health } from "../types";
import type { Member, Mention } from "./types";
import { mentionQuery, reconcileMentions } from "./mentionEditing";

type Props = Omit<ComponentProps<typeof MarkdownEditor>, "onChange" | "ref"> & {
  agents: Agent[];
  members?: Member[];
  mentions: Mention[];
  onChange: (value: string, mentions: Mention[]) => void;
};

export const MentionEditor = forwardRef<HTMLTextAreaElement, Props>(
  function MentionEditor(
    {
      agents,
      members = [],
      mentions,
      value,
      onChange,
      onKeyDown,
      onSelect,
      onBlur,
      ...props
    },
    ref,
  ) {
    const input = useRef<HTMLTextAreaElement>(null);
    useImperativeHandle(ref, () => input.current!, []);
    const channels = useQuery<Channel[]>("/channels");
    const health = useQuery<Health>("/health");
    const [caret, setCaret] = useState(0);
    const [active, setActive] = useState(0);
    const [open, setOpen] = useState(false);
    const listId = useId();
    const query = open && !props.disabled ? mentionQuery(value, caret) : null;
    const memberAgents = new Set(members.map((m) => m.agent_id));
    const choices = [
      ...members.map((m) => ({
        agent: agents.find((a) => a.id === m.agent_id),
        name: m.alias,
        channelId: m.channel_id,
        member: true,
      })),
      ...agents
        .filter((a) => !memberAgents.has(a.id))
        .map((a) => ({
          agent: a,
          name: a.name,
          channelId: null,
          member: false,
        })),
    ]
      .filter(
        (c) =>
          c.agent &&
          query &&
          (c.name + " " + c.agent.name + " " + c.agent.description)
            .toLowerCase()
            .includes(query.query.toLowerCase()),
      )
      .map((c) => {
        const model = c.agent!.config.model;
        const channelId = c.channelId || model.channel_id;
        const channel = channels.data?.find((ch) => ch.id === channelId);
        const reason =
          c.channelId || model.provider === "channel"
            ? !channels.data
              ? "正在检查运行时"
              : !channel
                ? "运行时已移除"
                : !channel.enabled
                  ? "运行时已停用"
                  : channel.config.requires_api_key && !channel.has_credential
                    ? "运行时缺少凭据"
                    : ""
            : model.provider === "configured" && !health.data?.legacy_live_ready
              ? "尚未配置运行时"
              : "";
        return { ...c, reason };
      })
      .slice(0, 12);
    const selected = Math.min(active, Math.max(0, choices.length - 1));
    const choose = (index: number) => {
      const choice = choices[index];
      if (!query || !choice?.agent || choice.reason) return;
      const text = "@" + choice.name;
      const next =
        value.slice(0, query.start) + text + " " + value.slice(query.end);
      if (props.maxLength && next.length > props.maxLength) return;
      const refs = reconcileMentions(value, next, mentions);
      refs.push({
        agent_id: choice.agent.id,
        start: query.start,
        end: query.start + text.length,
        text,
      });
      onChange(
        next,
        refs.sort((a, b) => a.start - b.start),
      );
      setOpen(false);
      requestAnimationFrame(() => {
        input.current?.focus();
        input.current?.setSelectionRange(
          query.start + text.length + 1,
          query.start + text.length + 1,
        );
      });
    };
    const rect = input.current?.getBoundingClientRect();
    const height = Math.min(choices.length * 65 + 12, 260);
    const below = rect && window.innerHeight - rect.bottom > height + 8;
    return (
      <>
        <MarkdownEditor
          {...props}
          ref={input}
          value={value}
          aria-autocomplete="list"
          aria-controls={query && choices.length ? listId : undefined}
          aria-expanded={!!query && !!choices.length}
          aria-activedescendant={
            query && choices.length ? listId + "-" + selected : undefined
          }
          onChange={(next) => {
            onChange(next, reconcileMentions(value, next, mentions));
            setCaret(input.current?.selectionStart ?? next.length);
            setActive(0);
            setOpen(true);
          }}
          onSelect={(event) => {
            setCaret(event.currentTarget.selectionStart);
            onSelect?.(event);
          }}
          onBlur={(event) => {
            setOpen(false);
            onBlur?.(event);
          }}
          onKeyDown={(event) => {
            if (!event.nativeEvent.isComposing && query && choices.length) {
              if (["ArrowDown", "ArrowUp"].includes(event.key)) {
                event.preventDefault();
                setActive(
                  (selected +
                    (event.key === "ArrowDown" ? 1 : -1) +
                    choices.length) %
                    choices.length,
                );
                return;
              }
              if (event.key === "Escape") {
                event.preventDefault();
                setOpen(false);
                return;
              }
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                choose(selected);
                return;
              }
            }
            onKeyDown?.(event);
          }}
        />
        {query &&
          choices.length > 0 &&
          rect &&
          createPortal(
            <div
              className="agent-mention-list"
              id={listId}
              role="listbox"
              aria-label="可调用智能体"
              style={{
                position: "fixed",
                left: Math.max(
                  8,
                  Math.min(
                    rect.left,
                    window.innerWidth - Math.min(rect.width, 370) - 8,
                  ),
                ),
                width: Math.min(rect.width, 370),
                maxHeight: 260,
                top: below ? rect.bottom + 4 : undefined,
                bottom: below
                  ? undefined
                  : Math.max(8, window.innerHeight - rect.top + 4),
              }}
            >
              {choices.map((choice, index) => (
                <button
                  type="button"
                  role="option"
                  id={listId + "-" + index}
                  key={choice.agent!.id + choice.name}
                  aria-selected={index === selected}
                  aria-disabled={!!choice.reason}
                  className={index === selected ? "selected" : ""}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => choose(index)}
                >
                  <strong>@{choice.name}</strong>
                  <small>
                    {choice.reason ||
                      choice.agent!.description ||
                      (choice.member ? "当前任务成员" : "智能体库")}
                  </small>
                </button>
              ))}
            </div>,
            document.body,
          )}
      </>
    );
  },
);
