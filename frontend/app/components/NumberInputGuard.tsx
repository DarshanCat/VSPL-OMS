"use client";
import { useEffect } from "react";

/**
 * Scrolling the mouse wheel over a focused number field silently changes its value (OK quantity, PO quantity, ...).
 * Operators scroll the page while a quantity box still has focus, so numbers got modified by accident.
 * Number fields must be typed by hand only: while the pointer is over the focused number field, the wheel first
 * takes focus away from it, so the browser has nothing to step. Page scrolling is not affected.
 * One listener for the whole app; it also covers fields inside modals and any field added later.
 */
export default function NumberInputGuard() {
  useEffect(() => {
    const onWheel = (e: WheelEvent) => {
      const el = document.activeElement;
      if (el instanceof HTMLInputElement && el.type === "number" && e.target === el) {
        el.blur();
      }
    };
    document.addEventListener("wheel", onWheel, { passive: true });
    return () => document.removeEventListener("wheel", onWheel);
  }, []);
  return null;
}
