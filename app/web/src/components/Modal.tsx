import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import { X } from "lucide-react";

export function Modal({
  title,
  kicker,
  children,
  close,
  busy,
}: {
  title: string;
  kicker?: string;
  children: ReactNode;
  close: () => void;
  busy?: boolean;
}) {
  const dialogReference = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialogReference.current!;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    if (!element.open) element.showModal();
    return () => {
      if (element.open) element.close();
      document.body.style.overflow = previousOverflow;
    };
  }, []);
  useEffect(() => {
    if (busy) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [close, busy]);
  return (
    <dialog
      ref={dialogReference}
      aria-labelledby="modal-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) close();
      }}
    >
      <div className="modal-header">
        <div>
          {kicker && <span className="eyebrow">{kicker}</span>}
          <h2 id="modal-title">{title}</h2>
        </div>
        <button
          onClick={close}
          disabled={busy}
          className="icon-button"
          aria-label="Đóng"
        >
          <X size={18} />
        </button>
      </div>
      <div id="modal-content">{children}</div>
    </dialog>
  );
}
