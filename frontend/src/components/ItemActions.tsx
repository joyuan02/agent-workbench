import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { MoreHorizontal } from "lucide-react";

type Action = {
  label: string;
  onSelect: () => void;
  danger?: boolean;
  icon?: ReactNode;
};

export function useItemActions(label: string, actions: Action[]) {
  const [position, setPosition] = useState<{ x: number; y: number } | null>(
    null,
  );
  const menu = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const anchor = useRef<{
    element: HTMLElement;
    top: number;
    left: number;
  } | null>(null);
  const close = () => {
    setPosition(null);
    trigger.current?.focus({ preventScroll: true });
  };
  const open = (event: MouseEvent<HTMLElement>) => {
    event.preventDefault();
    event.stopPropagation();
    const rect = event.currentTarget.getBoundingClientRect();
    anchor.current = {
      element: event.currentTarget,
      top: rect.top,
      left: rect.left,
    };
    setPosition({
      x:
        event.type === "contextmenu" && event.clientX
          ? event.clientX
          : rect.left,
      y:
        event.type === "contextmenu" && event.clientY
          ? event.clientY
          : rect.bottom,
    });
  };
  useLayoutEffect(() => {
    if (!position || !menu.current) return;
    const rect = menu.current.getBoundingClientRect();
    menu.current.style.left =
      Math.max(8, Math.min(position.x, window.innerWidth - rect.width - 8)) +
      "px";
    menu.current.style.top =
      Math.max(8, Math.min(position.y, window.innerHeight - rect.height - 8)) +
      "px";
    menu.current
      .querySelector<HTMLButtonElement>("[role=menuitem]")
      ?.focus({ preventScroll: true });
  }, [position]);
  useEffect(() => {
    if (!position) return;
    const outside = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!menu.current?.contains(target) && !trigger.current?.contains(target))
        setPosition(null);
    };
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        close();
      }
    };
    const dismiss = () => setPosition(null);
    const dismissOnScroll = () => {
      const origin = anchor.current;
      if (!origin || !origin.element.isConnected) return dismiss();
      const rect = origin.element.getBoundingClientRect();
      // A queued scroll from revealing the trigger can arrive after the menu opens.
      // Close only when the anchor actually moves.
      if (
        Math.abs(rect.top - origin.top) > 0.5 ||
        Math.abs(rect.left - origin.left) > 0.5
      )
        dismiss();
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    window.addEventListener("resize", dismiss);
    window.addEventListener("scroll", dismissOnScroll, true);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("scroll", dismissOnScroll, true);
    };
  }, [position]);
  const keyboard = (event: KeyboardEvent<HTMLDivElement>) => {
    const elements = Array.from(
      menu.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]") ??
        [],
    );
    const index = elements.indexOf(document.activeElement as HTMLButtonElement);
    const next =
      event.key === "ArrowDown"
        ? (index + 1) % elements.length
        : event.key === "ArrowUp"
          ? (index + elements.length - 1) % elements.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? elements.length - 1
              : -1;
    if (next >= 0) {
      event.preventDefault();
      elements[next]?.focus({ preventScroll: true });
    }
    if (event.key === "Tab") setPosition(null);
  };
  return {
    onContextMenu: open,
    button: (
      <button
        ref={trigger}
        type="button"
        className="icon-button catalog-more"
        aria-label={"更多操作 · " + label}
        aria-haspopup="menu"
        aria-expanded={!!position}
        onClick={(event) =>
          position ? (event.stopPropagation(), close()) : open(event)
        }
      >
        <MoreHorizontal size={18} />
      </button>
    ),
    popup:
      position &&
      createPortal(
        <div
          ref={menu}
          className="catalog-context-menu"
          role="menu"
          aria-label={label + "操作"}
          style={{ left: position.x, top: position.y }}
          onKeyDown={keyboard}
          onClick={(e) => e.stopPropagation()}
          onContextMenu={(e) => e.preventDefault()}
        >
          {actions.map((action) => (
            <button
              key={action.label}
              type="button"
              role="menuitem"
              className={action.danger ? "danger-text" : ""}
              onClick={() => {
                close();
                action.onSelect();
              }}
            >
              {action.icon}
              {action.label}
            </button>
          ))}
        </div>,
        document.body,
      ),
  };
}
