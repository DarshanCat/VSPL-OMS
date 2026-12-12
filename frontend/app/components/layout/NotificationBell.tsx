"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Bell, CheckCheck } from "lucide-react";
import { AppNotification, getNotifications, getUnreadNotificationCount, markAllNotificationsRead, markNotificationRead } from "@/lib/api";

function ago(iso: string | null): string {
  if (!iso) return "";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

/** The bell in the top bar: the signed-in user's own notifications (PPC and Sales get the F1 "not done" notices). */
export function NotificationBell() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [unread, setUnread] = useState(0);
  const [items, setItems] = useState<AppNotification[]>([]);
  const [loading, setLoading] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  const count = useCallback(() => { getUnreadNotificationCount().then(setUnread).catch(() => undefined); }, []);

  useEffect(() => {
    count();
    const t = setInterval(count, 60000);
    return () => clearInterval(t);
  }, [count]);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    getNotifications().then((r) => { setItems(r.items); setUnread(r.unread); }).catch(() => undefined).finally(() => setLoading(false));
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  const openOne = async (n: AppNotification) => {
    if (!n.read) {
      setItems((xs) => xs.map((x) => (x.id === n.id ? { ...x, read: true } : x)));
      markNotificationRead(n.id).then(setUnread).catch(() => undefined);
    }
    if (n.link) { setOpen(false); router.push(n.link); }
  };

  const readAll = async () => {
    setItems((xs) => xs.map((x) => ({ ...x, read: true })));
    markAllNotificationsRead().then(setUnread).catch(() => undefined);
  };

  return (
    <div className="relative" ref={box}>
      <button onClick={() => setOpen(!open)} title="Notifications" aria-label="Notifications"
        className="relative rounded-lg p-2 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-700 dark:hover:bg-zinc-800 dark:hover:text-zinc-200 transition-colors">
        <Bell className="h-4 w-4" />
        {unread > 0 && (
          <span className="absolute -top-0.5 -right-0.5 flex min-w-[16px] h-4 items-center justify-center rounded-full bg-rose-500 px-1 text-[9px] font-extrabold text-white ring-2 ring-white dark:ring-zinc-900">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 mt-2 w-96 max-w-[92vw] rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shadow-xl z-50">
          <div className="flex items-center justify-between border-b border-zinc-100 dark:border-zinc-800 px-4 py-2.5">
            <h5 className="text-xs font-bold text-zinc-900 dark:text-zinc-100">Notifications {unread > 0 && <span className="ml-1 text-rose-600">({unread} new)</span>}</h5>
            {unread > 0 && (
              <button onClick={readAll} className="inline-flex items-center gap-1 text-[11px] font-bold text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200">
                <CheckCheck className="h-3.5 w-3.5" /> Mark all read
              </button>
            )}
          </div>
          <div className="max-h-[420px] overflow-y-auto p-2 space-y-1.5">
            {loading && items.length === 0 ? (
              <p className="p-4 text-center text-xs text-zinc-400">Loading...</p>
            ) : items.length === 0 ? (
              <p className="p-6 text-center text-xs text-zinc-400">No notifications yet.</p>
            ) : items.map((n) => (
              <button key={n.id} type="button" onClick={() => openOne(n)}
                className={`w-full text-left rounded-lg border p-2.5 transition-colors ${n.read
                  ? "border-zinc-100 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800/60"
                  : n.severity === "warning"
                    ? "border-amber-200 dark:border-amber-900/50 bg-amber-50 dark:bg-amber-950/30 hover:bg-amber-100/70"
                    : "border-blue-200 dark:border-blue-900/50 bg-blue-50 dark:bg-blue-950/30 hover:bg-blue-100/70"}`}>
                <div className="flex items-start justify-between gap-2">
                  <p className={`text-xs ${n.read ? "font-semibold text-zinc-700 dark:text-zinc-300" : "font-extrabold text-zinc-900 dark:text-zinc-50"}`}>{n.title}</p>
                  <span className="shrink-0 text-[10px] text-zinc-400">{ago(n.created_at)}</span>
                </div>
                {n.body && <p className="mt-1 text-[11px] leading-snug text-zinc-600 dark:text-zinc-400">{n.body}</p>}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
