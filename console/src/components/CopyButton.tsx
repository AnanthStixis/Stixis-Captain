// Copy to the clipboard on every Captain address, including plain-http QA installs.
//
// Mantine's CopyButton uses navigator.clipboard only. Chrome offers that API on https and
// localhost alone, so on http://<test address> the button did nothing. This drop-in keeps
// Mantine's render-prop API and falls back to the older copy command (still allowed on a
// click), and as a last resort shows the text selected so the person can press Ctrl+C.
import { useEffect, useRef, useState, type ReactNode } from "react";

function legacyCopy(text: string): boolean {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "0";
  ta.style.left = "0";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  const prev = document.activeElement as HTMLElement | null;
  ta.select();
  ta.setSelectionRange(0, text.length);
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  document.body.removeChild(ta);
  prev?.focus?.();
  return ok;
}

/** Copies `text`. Returns true when the clipboard was written. */
export async function copyText(text: string): Promise<boolean> {
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // fall through: permission denied or document not focused
    }
  }
  if (legacyCopy(text)) return true;
  window.prompt("Copy this with Ctrl+C, then press Enter:", text);
  return false;
}

export function CopyButton({
  value,
  timeout = 1500,
  children,
}: {
  value: string;
  timeout?: number;
  children: (p: { copied: boolean; copy: () => void }) => ReactNode;
}) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number>();
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const copy = () => {
    void copyText(value).then((ok) => {
      if (!ok) return;
      setCopied(true);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), timeout);
    });
  };
  return <>{children({ copied, copy })}</>;
}
