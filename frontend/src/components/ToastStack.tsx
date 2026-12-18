import { useEffect, useRef, useState } from "react";

export interface ToastMessage {
  id: number;
  kind: "success" | "error" | "info";
  text: string;
}

interface ToastStackProps {
  toasts: ToastMessage[];
  onDismiss: (id: number) => void;
}

function ToastCard({
  toast,
  onDismiss,
}: {
  toast: ToastMessage;
  onDismiss: (id: number) => void;
}) {
  const [visible, setVisible] = useState(false);
  const [closing, setClosing] = useState(false);
  const pausedRef = useRef(false);
  const remainingRef = useRef(toast.kind === "error" ? 6500 : 4200);
  const lastTickRef = useRef<number>(Date.now());

  useEffect(() => {
    const raf = window.requestAnimationFrame(() => setVisible(true));
    return () => window.cancelAnimationFrame(raf);
  }, []);

  useEffect(() => {
    const onVisChange = () => {
      pausedRef.current = document.hidden;
      lastTickRef.current = Date.now();
    };
    document.addEventListener("visibilitychange", onVisChange);
    const interval = window.setInterval(() => {
      const now = Date.now();
      if (!pausedRef.current && !document.hidden) {
        remainingRef.current -= now - lastTickRef.current;
        if (remainingRef.current <= 0) {
          setClosing(true);
          window.setTimeout(() => onDismiss(toast.id), 180);
        }
      }
      lastTickRef.current = now;
    }, 200);
    return () => {
      document.removeEventListener("visibilitychange", onVisChange);
      window.clearInterval(interval);
    };
  }, [onDismiss, toast.id]);

  function handleClose() {
    setClosing(true);
    window.setTimeout(() => onDismiss(toast.id), 180);
  }

  const toneClasses =
    toast.kind === "error"
      ? "border-rose-200 bg-rose-50/95 text-rose-900"
      : toast.kind === "success"
        ? "border-emerald-200 bg-white/95 text-slate-900"
        : "border-slate-200 bg-white/95 text-slate-900";

  const dotClasses =
    toast.kind === "error"
      ? "bg-rose-500"
      : toast.kind === "success"
        ? "bg-emerald-500"
        : "bg-slate-900";

  return (
    <div
      role={toast.kind === "error" ? "alert" : "status"}
      data-visible={visible}
      data-closing={closing}
      onMouseEnter={() => {
        pausedRef.current = true;
      }}
      onMouseLeave={() => {
        lastTickRef.current = Date.now();
        pausedRef.current = false;
      }}
      className={`toast-item pointer-events-auto flex w-full max-w-sm items-start gap-2.5 rounded-lg border px-3.5 py-3 shadow-lg backdrop-blur-md ${toneClasses}`}
    >
      <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${dotClasses}`} />
      <p className="flex-1 text-xs font-medium leading-relaxed">{toast.text}</p>
      <button
        type="button"
        onClick={handleClose}
        aria-label="Dismiss notification"
        className="shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-900"
      >
        Close
      </button>
    </div>
  );
}

export function ToastStack({ toasts, onDismiss }: ToastStackProps) {
  if (toasts.length === 0) return null;
  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed bottom-4 right-4 z-50 flex flex-col gap-2"
    >
      {toasts.slice(-4).map((t) => (
        <ToastCard key={t.id} toast={t} onDismiss={onDismiss} />
      ))}
    </div>
  );
}
