"use client"

import Link from "next/link"
import { ArrowLeft } from "lucide-react"
import { GlobeSatellites } from "@/components/ui/cobe-globe-satellites"

export default function GlobeSatellitesDemo() {
  return (
    <div className="relative flex min-h-screen w-full flex-col items-center justify-center bg-background p-6 text-foreground">
      <div className="absolute top-6 left-6 flex items-center gap-4">
        <Link
          href="/"
          className="inline-flex h-8 items-center gap-2 rounded-[8px] border border-border bg-[#19191b] px-3 text-xs font-medium text-foreground transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] hover:bg-[#232325]"
        >
          <ArrowLeft className="size-4" strokeWidth={1.5} />
          Back to mission control
        </Link>
        <span className="text-[13px] text-[#a1a1a6]">
          Standalone orbital globe
        </span>
      </div>
      <div className="w-full max-w-[520px]">
        <GlobeSatellites />
      </div>
    </div>
  )
}
