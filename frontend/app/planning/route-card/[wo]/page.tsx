"use client";
import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { AlertTriangle, ArrowLeft, Loader2, Printer, RefreshCw } from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import { RouteCardSheet, ROUTE_CARD_CSS } from "@/app/components/planning/RouteCardSheet";
import { getRouteCard, planningErrorText, RouteCard } from "@/lib/api";

export default function RouteCardPage() {
  const params = useParams<{ wo: string }>();
  const wo = decodeURIComponent(String(params?.wo || ""));
  const [card, setCard] = useState<RouteCard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setCard(await getRouteCard(wo));
    } catch (err: any) {
      setError(planningErrorText(err, "Could not load the route card."));
    } finally {
      setLoading(false);
    }
  }, [wo]);

  useEffect(() => { if (wo) load(); }, [wo, load]);

  return (
    <AppShell>
      <style>{ROUTE_CARD_CSS}</style>
      <style>{`
        @media print{
          body *{visibility:hidden}
          .rc-print,.rc-print *{visibility:visible}
          .rc-print{position:absolute;left:0;top:0;width:100%}
        }
      `}</style>

      <div className="mx-auto max-w-[1100px] space-y-4">
        <div className="rc-noprint flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <Link href="/planning/wo-release-search" className="inline-flex items-center gap-1 text-xs font-bold text-zinc-600 dark:text-zinc-300 hover:underline">
              <ArrowLeft className="h-3.5 w-3.5" /> Work orders
            </Link>
            <h1 className="text-lg font-extrabold text-zinc-900 dark:text-zinc-100">Route card · {wo}</h1>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" onClick={load} disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-3 py-2 text-xs font-bold text-zinc-700 dark:text-zinc-200 disabled:opacity-50">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /> Refresh
            </button>
            <button type="button" onClick={() => window.print()} disabled={!card}
              className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 px-3.5 py-2 text-xs font-bold text-white disabled:opacity-50">
              <Printer className="h-3.5 w-3.5" /> Print (A4 portrait)
            </button>
          </div>
        </div>

        {error && (
          <div className="rc-noprint flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-900 dark:bg-rose-950/40 p-3 text-xs font-semibold text-rose-700 dark:text-rose-300" role="alert">
            <AlertTriangle className="h-4 w-4 shrink-0" /> <span>{error}</span>
          </div>
        )}
        {loading && !card && (
          <div className="rc-noprint flex items-center gap-2 text-sm text-zinc-500"><Loader2 className="h-4 w-4 animate-spin" /> Building the route card…</div>
        )}

        {card && (
          <div className="rc-print">
            <RouteCardSheet card={card} />
          </div>
        )}
      </div>
    </AppShell>
  );
}
