"use client"

import Link from "next/link"
import { Globe, Loader2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Slider } from "@/components/ui/slider"
import type { RunPhase } from "@/hooks/use-simulation-stream"
import { logUiAction } from "@/lib/dev-log"
import type {
  DataSourceId,
  ProtocolId,
  ScenarioSummary,
  TerminalNode,
  TimeMode,
} from "@/lib/types"

export const PROTOCOL_OPTIONS: {
  id: ProtocolId
  label: string
  tag?: string
}[] = [
  { id: "aodv", label: "AODV" },
  { id: "olsr", label: "OLSR" },
  { id: "practical_predictive", label: "Practical predictive" },
  { id: "predictive", label: "Predictive", tag: "benchmark" },
]

export const DATA_SOURCE_OPTIONS: {
  id: DataSourceId
  label: string
  shortLabel: string
}[] = [
  { id: "synthetic", label: "Synthetic", shortLabel: "Synthetic" },
  { id: "celestrak", label: "Real (CelesTrak)", shortLabel: "CelesTrak" },
  { id: "spacetrack", label: "Real (Space-Track)", shortLabel: "Space-Track" },
]

const SAT_GROUP_PRESETS = ["starlink", "oneweb", "iridium-NEXT", "stations"]

export type BackendHealth = "checking" | "ready" | "error"

interface ControlSidebarProps {
  scenarios: ScenarioSummary[]
  selectedScenario: string
  onScenarioChange: (filename: string) => void
  dataSource: DataSourceId
  onDataSourceChange: (source: DataSourceId) => void
  satGroup: string
  onSatGroupChange: (group: string) => void
  timeMode: TimeMode
  onTimeModeChange: (mode: TimeMode) => void
  elementsLoading: boolean
  elementsError: boolean
  protocol: ProtocolId
  onProtocolChange: (protocol: ProtocolId) => void
  maxSats: number
  onMaxSatsChange: (value: number) => void
  durationS: number
  onDurationChange: (value: number) => void
  timeStepS: number
  onTimeStepChange: (value: number) => void
  runPhase: RunPhase
  backendHealth: BackendHealth
  isPlaying: boolean
  hasFrames: boolean
  mockMode: boolean
  onToggleMockMode: () => void
  onRun: () => void
  onTogglePlay: () => void
  onReset: () => void
  terminals: TerminalNode[]
  selectedTerminalId: string | null
  onSelectTerminal: (terminal: TerminalNode) => void
}

function connectionStatus(
  runPhase: RunPhase,
  mockMode: boolean,
  backendHealth: BackendHealth
): { label: string; dotClass: string } {
  if (mockMode) {
    return { label: "Mock", dotClass: "bg-[#e5a00d]" }
  }
  if (runPhase === "connecting" || backendHealth === "checking") {
    return { label: "Checking", dotClass: "bg-[#85858b]" }
  }
  if (runPhase === "error" || backendHealth === "error") {
    return { label: "Offline", dotClass: "bg-[#e5484d]" }
  }
  if (runPhase === "running") {
    return { label: "Live", dotClass: "bg-[#4cc38a]" }
  }
  return { label: "Ready", dotClass: "bg-[#4cc38a]" }
}

export function ControlSidebar({
  scenarios,
  selectedScenario,
  onScenarioChange,
  dataSource,
  onDataSourceChange,
  satGroup,
  onSatGroupChange,
  timeMode,
  onTimeModeChange,
  elementsLoading,
  elementsError,
  protocol,
  onProtocolChange,
  maxSats,
  onMaxSatsChange,
  durationS,
  onDurationChange,
  timeStepS,
  onTimeStepChange,
  runPhase,
  backendHealth,
  isPlaying,
  hasFrames,
  mockMode,
  onToggleMockMode,
  onRun,
  onTogglePlay,
  onReset,
  terminals,
  selectedTerminalId,
  onSelectTerminal,
}: ControlSidebarProps) {
  const status = connectionStatus(runPhase, mockMode, backendHealth)
  const isRunning = runPhase === "connecting" || runPhase === "running"
  const runDisabled =
    isRunning ||
    (!mockMode && elementsLoading) ||
    (!mockMode && dataSource !== "synthetic" && elementsError)

  return (
    <aside className="flex w-full shrink-0 flex-col gap-6 border-b border-border bg-[#0f0f10] p-4 lg:w-[272px] lg:border-r lg:border-b-0">
      {/* Brand header */}
      <div className="flex h-9 items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <svg
            width="16"
            height="16"
            viewBox="0 0 16 16"
            fill="none"
            className="shrink-0 text-foreground"
            aria-hidden="true"
          >
            <ellipse
              cx="8"
              cy="8"
              rx="6.25"
              ry="3"
              transform="rotate(-28 8 8)"
              stroke="currentColor"
              strokeWidth="1.5"
            />
            <circle cx="12.2" cy="5.7" r="1.5" fill="currentColor" />
          </svg>
          <span className="text-[15px] leading-none font-semibold text-foreground">
            satcom-protocol
          </span>
        </div>
        <span className="flex items-center gap-1.5 font-mono text-xs text-muted-foreground">
          <span className={`size-1.5 rounded-full ${status.dotClass}`} />
          {status.label}
        </span>
      </div>

      {/* Simulation controls */}
      <section className="space-y-3">
        <h2 className="mb-2 text-xs font-normal text-[#a1a1a6]">Simulation</h2>

        <div className="space-y-1">
          <label
            htmlFor="data-source-select"
            className="block text-xs text-[#a1a1a6]"
          >
            Data source
          </label>
          <Select
            value={dataSource}
            onValueChange={(val) => {
              if (val) {
                logUiAction("data-source-select", { source: val })
                onDataSourceChange(val as DataSourceId)
              }
            }}
          >
            <SelectTrigger
              id="data-source-select"
              aria-label="Select satellite data source"
              className="h-9 w-full rounded-[8px] border-border bg-[#19191b] px-3 text-[13px] text-foreground hover:bg-[#1f1f22]"
            >
              <SelectValue placeholder="Data source">
                {DATA_SOURCE_OPTIONS.find((d) => d.id === dataSource)?.label ??
                  dataSource}
              </SelectValue>
            </SelectTrigger>
            <SelectContent className="rounded-[10px] border-border bg-[#19191b] text-foreground">
              {DATA_SOURCE_OPTIONS.map((opt) => (
                <SelectItem
                  key={opt.id}
                  value={opt.id}
                  className="rounded-[6px] text-[13px]"
                >
                  {opt.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        {dataSource !== "synthetic" && (
          <div className="space-y-1.5">
            <label
              htmlFor="sat-group-input"
              className="block text-xs text-[#a1a1a6]"
            >
              Satellite group
            </label>
            <input
              id="sat-group-input"
              type="text"
              value={satGroup}
              onChange={(e) => onSatGroupChange(e.target.value)}
              placeholder="starlink"
              className="h-8 w-full rounded-[8px] border border-border bg-[#19191b] px-3 font-mono text-xs text-foreground outline-none transition-colors duration-150 focus:border-[#4da3ff]"
            />
            <div className="flex flex-wrap gap-1">
              {SAT_GROUP_PRESETS.map((preset) => (
                <button
                  key={preset}
                  type="button"
                  onClick={() => {
                    logUiAction("sat-group-preset", { group: preset })
                    onSatGroupChange(preset)
                  }}
                  className={`rounded-[6px] border px-1.5 py-0.5 font-mono text-[11px] transition-colors ${
                    satGroup.toLowerCase() === preset.toLowerCase()
                      ? "border-[#4da3ff]/60 bg-[#4da3ff]/15 text-[#8dc4ff]"
                      : "border-border bg-[#19191b] text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {preset}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="space-y-1">
          <label
            htmlFor="time-mode-select"
            className="block text-xs text-[#a1a1a6]"
          >
            Start time
          </label>
          <Select
            value={timeMode}
            onValueChange={(val) => {
              if (val) {
                logUiAction("time-mode-select", { timeMode: val })
                onTimeModeChange(val as TimeMode)
              }
            }}
          >
            <SelectTrigger
              id="time-mode-select"
              aria-label="Select scenario start time mode"
              className="h-9 w-full rounded-[8px] border-border bg-[#19191b] px-3 text-[13px] text-foreground hover:bg-[#1f1f22]"
            >
              <SelectValue placeholder="Start time">
                {timeMode === "now" ? "Now (UTC)" : "Data epoch"}
              </SelectValue>
            </SelectTrigger>
            <SelectContent className="rounded-[10px] border-border bg-[#19191b] text-foreground">
              <SelectItem value="epoch" className="rounded-[6px] text-[13px]">
                Data epoch
              </SelectItem>
              <SelectItem value="now" className="rounded-[6px] text-[13px]">
                Now (UTC)
              </SelectItem>
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="scenario-select"
            className="block text-xs text-[#a1a1a6]"
          >
            Scenario
          </label>
          <Select
            value={selectedScenario}
            onValueChange={(val) => {
              if (val) {
                logUiAction("scenario-select", { scenario: val })
                onScenarioChange(val)
              }
            }}
          >
            <SelectTrigger
              id="scenario-select"
              aria-label="Select scenario"
              className="h-9 w-full rounded-[8px] border-border bg-[#19191b] px-3 text-[13px] text-foreground hover:bg-[#1f1f22]"
            >
              <SelectValue placeholder="Select scenario" />
            </SelectTrigger>
            <SelectContent className="rounded-[10px] border-border bg-[#19191b] text-foreground">
              {scenarios.map((s) => (
                <SelectItem
                  key={s.filename}
                  value={s.filename}
                  className="rounded-[6px] text-[13px]"
                >
                  {s.filename}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-1">
          <label
            htmlFor="protocol-select"
            className="block text-xs text-[#a1a1a6]"
          >
            Routing protocol
          </label>
          <Select
            value={protocol}
            onValueChange={(val) => {
              if (val) {
                logUiAction("protocol-select", { protocol: val })
                onProtocolChange(val as ProtocolId)
              }
            }}
          >
            <SelectTrigger
              id="protocol-select"
              aria-label="Select routing protocol"
              className="h-9 w-full rounded-[8px] border-border bg-[#19191b] px-3 text-[13px] text-foreground hover:bg-[#1f1f22]"
            >
              <SelectValue placeholder="Select protocol">
                {PROTOCOL_OPTIONS.find((p) => p.id === protocol)?.label ??
                  protocol}
              </SelectValue>
            </SelectTrigger>
            <SelectContent className="rounded-[10px] border-border bg-[#19191b] text-foreground">
              {PROTOCOL_OPTIONS.map((p) => (
                <SelectItem
                  key={p.id}
                  value={p.id}
                  className="rounded-[6px] text-[13px]"
                >
                  <span className="flex items-center gap-2">
                    <span>{p.label}</span>
                    {p.tag && (
                      <span className="font-mono text-xs text-[#85858b]">
                        {p.tag}
                      </span>
                    )}
                  </span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-2 pt-1">
          <div className="flex items-center justify-between text-xs">
            <span className="text-[#a1a1a6]">Satellites</span>
            <span className="font-mono tabular-nums text-foreground">
              {maxSats}
            </span>
          </div>
          <Slider
            value={[maxSats]}
            min={15}
            max={300}
            step={15}
            aria-label="Maximum satellites"
            onValueChange={(val) => {
              const next = Array.isArray(val) ? val[0] : val
              if (typeof next === "number" && Number.isFinite(next)) {
                logUiAction("max-sats-slider", { maxSats: next })
                onMaxSatsChange(next)
              }
            }}
          />
          <div className="flex justify-between font-mono text-xs tabular-nums text-[#85858b]">
            <span>15</span>
            <span>300</span>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="space-y-1">
            <label
              htmlFor="duration-input"
              className="block text-xs text-[#a1a1a6]"
            >
              Duration (s)
            </label>
            <input
              id="duration-input"
              type="number"
              min={10}
              max={600}
              step={10}
              value={durationS}
              onChange={(e) => {
                const n = Number(e.target.value)
                if (Number.isFinite(n) && n >= 5) {
                  logUiAction("duration-input", { durationS: n })
                  onDurationChange(n)
                }
              }}
              className="h-9 w-full rounded-[8px] border border-border bg-[#19191b] px-3 font-mono text-[13px] tabular-nums text-foreground outline-none transition-colors duration-150 focus:border-[#4da3ff]"
            />
          </div>

          <div className="space-y-1">
            <label
              htmlFor="timestep-input"
              className="block text-xs text-[#a1a1a6]"
            >
              Step (s)
            </label>
            <input
              id="timestep-input"
              type="number"
              min={1}
              max={60}
              step={1}
              value={timeStepS}
              onChange={(e) => {
                const n = Number(e.target.value)
                if (Number.isFinite(n) && n >= 1) {
                  logUiAction("timestep-input", { timeStepS: n })
                  onTimeStepChange(n)
                }
              }}
              className="h-9 w-full rounded-[8px] border border-border bg-[#19191b] px-3 font-mono text-[13px] tabular-nums text-foreground outline-none transition-colors duration-150 focus:border-[#4da3ff]"
            />
          </div>
        </div>

        <div className="flex flex-col gap-2 pt-1">
          <Button
            size="lg"
            onClick={() => {
              logUiAction("run-button", {
                scenario: selectedScenario,
                protocol,
                maxSats,
                dataSource,
                satGroup,
                timeMode,
              })
              onRun()
            }}
            disabled={runDisabled}
            className="h-9 w-full"
          >
            {elementsLoading && !mockMode ? (
              <>
                <Loader2 className="size-4 animate-spin" strokeWidth={1.5} />
                Loading elements…
              </>
            ) : isRunning ? (
              <>
                <Loader2 className="size-4 animate-spin" strokeWidth={1.5} />
                Running
              </>
            ) : (
              "Run simulation"
            )}
          </Button>

          <div className="grid grid-cols-2 gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                logUiAction("pause-resume-button", { wasPlaying: isPlaying })
                onTogglePlay()
              }}
              disabled={!hasFrames}
              className="h-8 w-full"
            >
              {isPlaying ? "Pause" : "Resume"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                logUiAction("reset-button")
                onReset()
              }}
              aria-label="Reset simulation"
              className="h-8 w-full"
            >
              Reset
            </Button>
          </div>
        </div>

        <div className="flex items-center justify-between border-t border-border pt-3">
          <span className="text-[13px] text-[#a1a1a6]">Offline mock data</span>
          <button
            type="button"
            onClick={() => {
              logUiAction("mock-mode-toggle", { nextMockMode: !mockMode })
              onToggleMockMode()
            }}
            aria-label="Toggle offline mock simulation mode"
            aria-pressed={mockMode}
            className={`h-7 rounded-[6px] border px-3 font-mono text-xs transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] ${
              mockMode
                ? "border-white/20 bg-[#232325] text-foreground"
                : "border-border bg-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            {mockMode ? "On" : "Off"}
          </button>
        </div>
      </section>

      {/* Ground terminals */}
      <section className="flex min-h-0 flex-1 flex-col">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-xs font-normal text-[#a1a1a6]">
            Ground terminals
          </h2>
          <span className="font-mono text-xs tabular-nums text-muted-foreground">
            {terminals.length}
          </span>
        </div>

        {terminals.length === 0 ? (
          <p className="py-2 text-xs text-muted-foreground">
            No ground sites defined in this scenario
          </p>
        ) : (
          <div className="space-y-1 overflow-y-auto">
            {terminals.map((t) => {
              const isUT = t.role === "user_terminal"
              const isSelected = selectedTerminalId === t.id
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => {
                    logUiAction("terminal-card", { id: t.id, role: t.role })
                    onSelectTerminal(t)
                  }}
                  className={`flex h-9 w-full items-center gap-2 rounded-[8px] px-2 text-left transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] focus-visible:ring-2 focus-visible:ring-[#4da3ff]/60 focus-visible:outline-none ${
                    isSelected
                      ? "bg-[#232325] shadow-[inset_0_1px_0_rgba(255,255,255,0.08)] ring-1 ring-white/[0.14]"
                      : "hover:bg-[#19191b]"
                  }`}
                >
                  <span className="flex size-4 shrink-0 items-center justify-center">
                    <span
                      className={`size-1.5 rounded-full ${
                        isUT ? "bg-[#4da3ff]" : "bg-[#e5a00d]"
                      }`}
                    />
                  </span>
                  <span className="truncate text-[13px] font-medium text-foreground">
                    {t.id}
                  </span>
                  <span className="shrink-0 font-mono text-xs text-muted-foreground">
                    {isUT ? "UT" : "GS"}
                  </span>
                  <span className="ml-auto shrink-0 font-mono text-xs tabular-nums text-muted-foreground">
                    {t.lat.toFixed(1)}°, {t.lon.toFixed(1)}°
                  </span>
                </button>
              )
            })}
          </div>
        )}
      </section>

      {/* Footer link */}
      <div className="mt-auto border-t border-border pt-3">
        <Link
          href="/demo"
          onClick={() => logUiAction("demo-link")}
          aria-label="Open standalone globe view"
          className="flex h-8 items-center gap-2 rounded-[8px] px-2 text-[13px] text-muted-foreground transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] hover:bg-[#19191b] hover:text-foreground"
        >
          <Globe className="size-4 shrink-0" strokeWidth={1.5} />
          <span>Standalone globe view</span>
        </Link>
      </div>
    </aside>
  )
}
