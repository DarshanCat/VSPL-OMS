"use client";
import React, { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { AlertTriangle, ArrowLeft, Loader2, Printer } from "lucide-react";
import { RouteCardSheet, ROUTE_CARD_CSS } from "@/app/components/planning/RouteCardSheet";
import { getRouteCard, planningErrorText, RouteCard } from "@/lib/api";

/** All route cards of a batch on one page: Print (or Save as PDF) once, A4 portrait, one card per page. */
function BatchRouteCards() {
  const sp = useSearchParams();
  const label = sp.get("label") || "";
  const wos = useMemo(
    () => Array.from(new Set((sp.get("wos") || "").split(",").map((s) => s.trim()).filter(Boolean))),
    [sp]
  );
  const [cards, setCards] = useState<Record<string, RouteCard>>({});
  const [failed, setFailed] = useState<Record<string, string>>({});
  const [done, setDone] = useState(0);

  const load = useCallback(async () => {
    setCards({});
    setFailed({});
    setDone(0);
    let next = 0;
    const worker = async () => {
      while (next < wos.length) {
        const wo = wos[next++];
        try {
          const c = await getRouteCard(wo);
          setCards((p) => ({ ...p, [wo]: c }));
        } catch (err: any) {
          setFailed((p) => ({ ...p, [wo]: planningErrorText(err, "Could not load the route card.") }));
        } finally {
          setDone((d) => d + 1);
        }
      }
    };
    await Promise.all(Array.from({ length: Math.min(4, wos.length) }, worker));
  }, [wos]);

  useEffect(() => { if (wos.length) load(); }, [wos, load]);

  const ready = done >= wos.length && wos.length > 0;
  const loaded = wos.filter((w) => cards[w]);

  return (
    <div className="min-h-screen bg-zinc-100 dark:bg-zinc-950 p-4">
      <style>{ROUTE_CARD_CSS}</style>
      <div className="mx-auto max-w-[1100px] space-y-4">
        <div className="rc-noprint flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <Link href="/planning/wo-release-search" className="inline-flex items-center gap-1 text-xs font-bold text-zinc-600 dark:text-zinc-300 hover:underline">
              <ArrowLeft className="h-3.5 w-3.5" /> Work orders
            </Link>
            <h1 className="text-lg font-extrabold text-zinc-900 dark:text-zinc-100">
              Route cards{label ? ` · batch ${label}` : ""} · {wos.length} work order{wos.length === 1 ? "" : "s"}
            </h1>
          </div>
          <button type="button" onClick={() => window.print()} disabled={!ready || loaded.length === 0}
            className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 px-3.5 py-2 text-xs font-bold text-white disabled:opacity-50">
            <Printer className="h-3.5 w-3.5" /> Print / Save all as PDF (A4 portrait)
          </button>
        </div>

        {wos.length === 0 && (
          <div className="rc-noprint text-sm text-zinc-500">No work orders given. Open this page from WO Release Search.</div>
        )}
        {!ready && wos.length > 0 && (
          <div className="rc-noprint flex items-center gap-2 text-sm text-zinc-500">
            <Loader2 className="h-4 w-4 animate-spin" /> Building route cards… {done} of {wos.length}
          </div>
        )}
        {Object.keys(failed).length > 0 && (
          <div className="rc-noprint rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-900 dark:bg-rose-950/40 p-3 text-xs font-semibold text-rose-700 dark:text-rose-300" role="alert">
            <div className="flex items-center gap-2"><AlertTriangle className="h-4 w-4" /> {Object.keys(failed).length} route card(s) could not be built and are left out:</div>
            <ul className="mt-1 list-disc pl-6">{Object.entries(failed).map(([w, m]) => <li key={w}>{w}: {m}</li>)}</ul>
          </div>
        )}

        {loaded.map((w) => <RouteCardSheet key={w} card={cards[w]} />)}
      </div>
    </div>
  );
}

export default function BatchRouteCardsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-sm text-zinc-500">Loading…</div>}>
      <BatchRouteCards />
    </Suspense>
  );
}
