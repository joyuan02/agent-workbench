import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CircleHelp } from "lucide-react";
import "./HelpTip.css";

/** Small visual help, with equivalent hover, keyboard and touch behavior. */
export function HelpTip({
  label,
  children,
}: {
  label: string;
  children: string;
}) {
  const id = useId(),
    button = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ left: 12, top: 12 });
  const clear = () => {
    if (timer.current) clearTimeout(timer.current);
  };
  const show = () => {
    clear();
    setOpen(true);
  };
  const hide = () => {
    clear();
    timer.current = setTimeout(() => setOpen(false), 150);
  };
  useEffect(() => () => clear(), []);
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const box = button.current?.getBoundingClientRect();
      const height = popup.current?.getBoundingClientRect().height ?? 176;
      if (box)
        setPosition({
          left: Math.max(
            12,
            Math.min(
              box.left,
              innerWidth - Math.min(320, innerWidth - 24) - 12,
            ),
          ),
          top:
            box.bottom + 8 + height > innerHeight - 12
              ? Math.max(12, box.top - height - 8)
              : box.bottom + 8,
        });
    };
    place();
    const outside = (event: PointerEvent) => {
      if (
        !(event.target instanceof Element) ||
        (!event.target.closest(`[data-help-popup="${id}"]`) &&
          !button.current?.contains(event.target))
      )
        setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
      }
    };
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape, true);
    };
  }, [open, id]);
  return (
    <>
      <button
        ref={button}
        type="button"
        className="help-tip-button"
        aria-label={`${label}说明`}
        aria-expanded={open}
        aria-describedby={open ? id : undefined}
        onPointerEnter={() => {
          clear();
          timer.current = setTimeout(() => setOpen(true), 200);
        }}
        onPointerLeave={hide}
        onFocus={show}
        onBlur={hide}
        onClick={(event) => {
          event.preventDefault();
          event.stopPropagation();
          clear();
          setOpen(true);
        }}
      >
        <CircleHelp size={16} aria-hidden="true" />
      </button>
      {open &&
        createPortal(
          <div
            ref={popup}
            id={id}
            data-help-popup={id}
            role="tooltip"
            className="help-tip-popup"
            style={position}
            onPointerEnter={clear}
            onPointerLeave={hide}
          >
            {children}
          </div>,
          document.body,
        )}
    </>
  );
}
