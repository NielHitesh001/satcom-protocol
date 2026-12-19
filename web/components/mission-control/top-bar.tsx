"use client"

import { AlertTriangle, Loader2 } from "lucide-react"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  DATA_SOURCE_OPTIONS,
  PROTOCOL_OPTIONS,
} from "@/components/mission-control/control-sidebar"
import { logUiAction } from "@/lib/dev-log"
import type { DataSourceId, ProtocolId } from "@/lib/types"

interface TopBarProps {
  selectedScenario: string
  protocol: ProtocolId
  activeTab: string
  onTabChange: (tab: string) => void
  simTimeS: number
  durationS: number
  mockMode: boolean
  dataSource: DataSourceId
  sourceGroup: string
  epochAgeHours: number | null
  isStale: boolean
  elementsLoading: boolean
  hasError?: boolean
}

function formatAge(ageHours: number | null): string {
  if (ageHours === null || !Number.isFinite(ageHours)) return "age —"
  if (ageHours < 1) return `${Math.round(ageHours * 60)}m old`
  if (ageHours >= 72) return `${(ageHours / 24).toFixed(1)}d old`
  return `${ageHours.toFixed(1)}h old`
}

export function TopBar({
  selectedScenario,
  protocol,
  activeTab,
  onTabChange,
  simTimeS,
  durationS,
  mockMode,
  dataSource,
  sourceGroup,
  epochAgeHours,
  isStale,
  elementsLoading,
  hasError = false,
}: TopBarProps) {
  const protocolMeta = PROTOCOL_OPTIONS.find((p) => p.id === protocol)
  const protocolLabel = protocolMeta ? protocolMeta.label : protocol
  const sourceMeta = DATA_SOURCE_OPTIONS.find((d) => d.id === dataSource)
  const sourceLabel = mockMode
    ? "Mock"
    : (sourceMeta?.shortLabel ?? dataSource)

  const showErrorState = !mockMode && !elementsLoading && hasError
  const showAmberWarning = !mockMode && !elementsLoading && !showErrorState && isStale
  const isReal = !mockMode && !showErrorState && dataSource !== "synthetic"

  return (
    <header className="flex min-h-14 flex-wrap items-center justify-between gap-4 border-b border-border bg-[#141415] px-4 py-2 lg:px-6">
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex flex-wrap items-baseline gap-3">
          <h1 className="text-base font-medium text-foreground">
            Mission control
          </h1>
          <span className="font-mono text-xs text-muted-foreground">
            {selectedScenario} · {protocolLabel}
            {protocolMeta?.tag ? ` (${protocolMeta.tag})` : ""}
          </span>
        </div>

        <div
          data-testid="data-source-badge"
          className={`inline-flex items-center gap-1.5 rounded-[8px] border px-2.5 py-1 font-mono text-xs ${
            showErrorState
              ? "border-[#e5484d]/50 bg-[#e5484d]/12 text-[#e5484d]"
              : showAmberWarning
                ? "border-[#e5a00d]/50 bg-[#e5a00d]/15 text-[#e5a00d]"
                : isReal
                  ? "border-[#4cc38a]/40 bg-[#4cc38a]/10 text-[#4cc38a]"
                  : "border-border bg-[#19191b] text-[#a1a1a6]"
          }`}
        >
          {elementsLoading && !mockMode ? (
            <>
              <Loader2 className="size-3 animate-spin" strokeWidth={1.75} />
              <span>{sourceLabel} · loading…</span>
            </>
          ) : showErrorState ? (
            <>
              <span className="size-1.5 shrink-0 rounded-full bg-[#e5484d]" />
              <span>
                {sourceLabel}
                {sourceGroup ? ` · ${sourceGroup}` : ""}
                {" · unavailable"}
              </span>
            </>
          ) : (
            <>
              {showAmberWarning ? (
                <AlertTriangle className="size-3 shrink-0" strokeWidth={1.75} />
              ) : (
                <span
                  className={`size-1.5 shrink-0 rounded-full ${
                    mockMode
                      ? "bg-[#e5a00d]"
                      : isReal
                        ? "bg-[#4cc38a]"
                        : "bg-[#85858b]"
                  }`}
                />
              )}
              <span>
                {sourceLabel}
                {sourceGroup ? ` · ${sourceGroup}` : ""}
                {" · "}
                {mockMode ? "offline" : formatAge(epochAgeHours)}
                {showAmberWarning ? " · Stale (>72h)" : ""}
              </span>
            </>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-4">
        <Tabs
          value={activeTab}
          onValueChange={(val) => {
            if (typeof val === "string") {
              logUiAction("telemetry-tab", { tab: val })
              onTabChange(val)
            }
          }}
        >
          <TabsList>
            <TabsTrigger value="live">Live</TabsTrigger>
            <TabsTrigger value="compare">Compare</TabsTrigger>
            <TabsTrigger value="results">Results</TabsTrigger>
          </TabsList>
        </Tabs>

        <div
          className="font-mono text-[13px] tabular-nums"
          aria-label="Simulation clock"
        >
          <span className="text-foreground">{simTimeS.toFixed(1)} s</span>
          <span className="text-muted-foreground">
            {" "}
            / {durationS.toFixed(1)} s
          </span>
        </div>
      </div>
    </header>
  )
}
