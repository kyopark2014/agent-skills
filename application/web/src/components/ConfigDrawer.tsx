import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

interface Props {
  title: string;
  options: string[];
  selected: string[];
  anchorEl: HTMLElement | null;
  mode?: "multi" | "single";
  onChange: (next: string[]) => void;
  onClose: () => void;
  footer?: ReactNode;
  /** "above" opens over the anchor, right-aligned (composer controls). */
  side?: "beside" | "above";
  /** "menu" is a compact macOS-style list for the composer model picker. */
  variant?: "default" | "menu";
}

function samePosition(
  prev: {
    left: number;
    top: number;
    width: number;
    maxHeight: number;
    placement: "right" | "left" | "above";
  } | null,
  next: {
    left: number;
    top: number;
    width: number;
    maxHeight: number;
    placement: "right" | "left" | "above";
  },
): boolean {
  return Boolean(
    prev &&
      prev.left === next.left &&
      prev.top === next.top &&
      prev.width === next.width &&
      prev.maxHeight === next.maxHeight &&
      prev.placement === next.placement,
  );
}

export function ConfigDrawer({
  title,
  options,
  selected,
  anchorEl,
  mode = "multi",
  onChange,
  onClose,
  footer,
  side = "beside",
  variant = "default",
}: Props) {
  const isMenu = variant === "menu";
  const menuRef = useRef<HTMLDivElement>(null);
  const didScrollSelectedRef = useRef(false);
  const [position, setPosition] = useState<{
    left: number;
    top: number;
    width: number;
    maxHeight: number;
    placement: "right" | "left" | "above";
  } | null>(null);

  function toggle(option: string) {
    if (mode === "single") {
      onChange([option]);
      onClose();
      return;
    }
    if (selected.includes(option)) {
      onChange(selected.filter((s) => s !== option));
    } else {
      onChange([...selected, option]);
    }
  }

  function updatePosition() {
    if (!anchorEl) return;
    const rect = anchorEl.getBoundingClientRect();
    const preferredWidth = Math.max(rect.width, 280);
    const preferred = Math.min(720, Math.floor(window.innerHeight - 16));
    const gap = 8;
    const pad = 8;

    if (side === "above") {
      const measuredWidth = menuRef.current?.offsetWidth ?? 0;
      const width = isMenu
        ? Math.min(
            Math.max(measuredWidth || 196, 168),
            window.innerWidth - pad * 2,
          )
        : Math.min(280, window.innerWidth - pad * 2);
      const composer = anchorEl.closest(".chat-input-wrap")?.getBoundingClientRect();
      const alignRight = isMenu && composer ? composer.right : rect.right;
      const anchorTop = rect.top;
      const menuGap = isMenu ? 6 : gap;
      const left = Math.max(pad, Math.min(alignRight - width, window.innerWidth - width - pad));
      const rowHeight = isMenu ? 26 : 36;
      const chrome = isMenu ? 12 : 56;
      const maxHeight = Math.max(120, Math.min(preferred, anchorTop - menuGap - pad));
      const height = Math.min(
        menuRef.current?.offsetHeight || chrome + options.length * rowHeight,
        maxHeight,
      );
      const top = Math.max(pad, anchorTop - menuGap - height);
      const next = { left, top, width, maxHeight, placement: "above" as const };
      setPosition((prev) => (samePosition(prev, next) ? prev : next));
      return;
    }

    const spaceRight = Math.max(0, window.innerWidth - rect.right - gap - pad);
    const spaceLeft = Math.max(0, rect.left - gap - pad);
    const placement: "right" | "left" =
      spaceRight >= Math.min(preferredWidth, 200) || spaceRight >= spaceLeft
        ? "right"
        : "left";
    const sideSpace = placement === "right" ? spaceRight : spaceLeft;
    const width = Math.min(preferredWidth, Math.max(220, sideSpace || preferredWidth));
    const left =
      placement === "right"
        ? Math.min(rect.right + gap, window.innerWidth - width - pad)
        : Math.max(pad, rect.left - gap - width);

    const measuredHeight = menuRef.current?.offsetHeight ?? 0;
    const estimatedHeight = Math.min(
      preferred,
      56 + Math.max(options.length, 1) * 36 + (footer ? 88 : 0),
    );
    const layoutHeight = measuredHeight > 0 ? measuredHeight : estimatedHeight;

    let top = rect.top;
    const overflowBottom = top + layoutHeight - (window.innerHeight - pad);
    if (overflowBottom > 0) top -= overflowBottom;
    top = Math.max(pad, top);

    const maxHeight = Math.min(
      preferred,
      Math.max(120, window.innerHeight - top - pad),
    );

    const next = { left, top, width, maxHeight, placement };
    setPosition((prev) => (samePosition(prev, next) ? prev : next));
  }

  useLayoutEffect(() => {
    updatePosition();
    if (!isMenu || didScrollSelectedRef.current) return;
    const selectedEl = menuRef.current?.querySelector<HTMLElement>("[aria-checked='true']");
    if (!selectedEl) return;
    selectedEl.scrollIntoView({ block: "nearest" });
    didScrollSelectedRef.current = true;
  }, [anchorEl, options.length, footer, position, isMenu]);

  useEffect(() => {
    if (!anchorEl) return;

    updatePosition();
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);

    function onPointerDown(e: MouseEvent) {
      const target = e.target as Node;
      if (menuRef.current?.contains(target)) return;
      if (anchorEl?.contains(target)) return;
      onClose();
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }

    document.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
      document.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [anchorEl, onClose]);

  if (!position) return null;

  return createPortal(
    <div
      ref={menuRef}
      className={`config-popover is-side is-${position.placement}${isMenu ? " is-menu" : ""}`}
      role={isMenu ? "menu" : "dialog"}
      aria-label={title}
      style={{
        left: position.left,
        top: position.top,
        width: isMenu ? "max-content" : position.width,
        maxWidth: isMenu ? "min(320px, calc(100vw - 16px))" : undefined,
        maxHeight: position.maxHeight,
      }}
    >
      {isMenu ? null : <div className="config-popover-header">{title}</div>}
      <div className="config-popover-list">
        {options.length === 0 ? (
          <div className="config-popover-empty">선택할 항목이 없습니다.</div>
        ) : (
          options.map((option) => {
            const isSelected = selected.includes(option);
            if (mode === "single") {
              return (
                <button
                  key={option}
                  type="button"
                  className={`config-popover-item config-popover-choice${isSelected ? " is-selected" : ""}`}
                  role="menuitemradio"
                  aria-checked={isSelected}
                  onClick={() => toggle(option)}
                >
                  {isMenu ? (
                    <span className="config-popover-check" aria-hidden="true">
                      {isSelected ? "✓" : ""}
                    </span>
                  ) : null}
                  <span>{option}</span>
                  {!isMenu && isSelected ? (
                    <span className="config-popover-check" aria-hidden="true">✓</span>
                  ) : null}
                </button>
              );
            }
            return (
              <label key={option} className="config-popover-item">
                <input
                  type="checkbox"
                  checked={isSelected}
                  onChange={() => toggle(option)}
                />
                <span>{option}</span>
              </label>
            );
          })
        )}
      </div>
      {footer ? <div className="config-popover-footer">{footer}</div> : null}
    </div>,
    document.body,
  );
}
