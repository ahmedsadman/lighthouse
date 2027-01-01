import type { ComponentChildren } from "preact";
import { useId, useLayoutEffect, useRef } from "preact/hooks";

interface Props {
  title: string;
  children: ComponentChildren;
  confirmLabel: string;
  /** Destructive action: the confirm button reads in the danger ink. */
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** A modal confirmation on the native <dialog>: Escape, Cancel and a click on the backdrop cancel; focus starts on
 * Cancel (the safe choice) and returns to where it was when the dialog closes. Render it only while open. */
export function ConfirmDialog({ title, children, confirmLabel, danger, onConfirm, onCancel }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const id = useId();

  useLayoutEffect(() => {
    const dialog = ref.current!;
    const back = document.activeElement as HTMLElement | null;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", ""); // environments without <dialog> support (jsdom)
    cancelRef.current?.focus();
    return () => {
      if (dialog.open && typeof dialog.close === "function") dialog.close();
      if (back?.isConnected) back.focus();
    };
  }, []);

  return (
    <dialog
      ref={ref}
      class="confirm"
      aria-labelledby={`${id}-t`}
      aria-describedby={`${id}-d`}
      onCancel={(e) => {
        e.preventDefault();
        onCancel();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onCancel();
        }
      }}
      onClick={(e) => {
        if (e.target === ref.current) onCancel();
      }}
    >
      <div class="confirm-in">
        <h2 id={`${id}-t`}>{title}</h2>
        <div id={`${id}-d`} class="confirm-body">
          {children}
        </div>
        <div class="confirm-actions">
          <button ref={cancelRef} type="button" class="btn" onClick={onCancel}>
            Cancel
          </button>
          <button type="button" class={danger ? "btn danger-solid" : "btn primary"} onClick={onConfirm}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  );
}
