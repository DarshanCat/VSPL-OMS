"use client";
import React, { useEffect } from "react";
import { useRouter } from "next/navigation";
import { AppShell } from "@/app/components/layout/AppShell";

// This screen now lives inside Rejection Stock (Operations & Planning). Old links and bookmarks land there.
export default function ConversionMappingMoved() {
  const router = useRouter();
  useEffect(() => { router.replace("/rejection-stock?tab=mapping"); }, [router]);
  return (
    <AppShell>
      <div className="p-10 text-center text-sm text-zinc-500">Opening Rejection Stock…</div>
    </AppShell>
  );
}
