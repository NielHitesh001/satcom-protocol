"use client"

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { logUiAction } from "@/lib/dev-log"
import type { FlowRecord, FlowStatus } from "@/lib/types"

interface TerminalsFlowsPanelProps {
  flows: FlowRecord[]
  selectedFlowId: string | null
  onSelectFlow: (flow: FlowRecord) => void
}

function formatLatencyMs(val: number | null): string {
  if (val === null || !Number.isFinite(val)) return "—"
  if (val > 0 && val < 0.05) return "<0.1 ms"
  return `${val.toFixed(1)} ms`
}

function flowState(status: FlowStatus): { label: string; dotClass: string } {
  if (status === "delivered") {
    return { label: "Delivered", dotClass: "bg-[#4cc38a]" }
  }
  if (status === "dropped") {
    return { label: "Dropped", dotClass: "bg-[#e5484d]" }
  }
  return { label: "Active", dotClass: "bg-[#4da3ff]" }
}

export function TerminalsFlowsPanel({
  flows,
  selectedFlowId,
  onSelectFlow,
}: TerminalsFlowsPanelProps) {
  return (
    <div className="flex flex-col rounded-[16px] border border-border bg-[#19191b] p-5">
      <div className="mb-3 flex items-center justify-between gap-2">
        <h2 className="text-sm font-medium text-foreground">Traffic flows</h2>
        <span className="font-mono text-xs tabular-nums text-muted-foreground">
          {flows.length}
        </span>
      </div>

      {flows.length === 0 ? (
        <div className="flex items-center justify-center rounded-[10px] border border-border bg-[#141415] px-4 py-10 text-center text-[13px] text-muted-foreground">
          Run simulation to stream multi-hop traffic flows
        </div>
      ) : (
        <div className="-mx-1 max-h-72 overflow-y-auto px-1">
          <Table>
            <TableHeader>
              <TableRow className="border-border hover:bg-transparent">
                <TableHead className="h-9 px-2 text-xs font-normal text-muted-foreground">
                  Route
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  Hops
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  Latency
                </TableHead>
                <TableHead className="h-9 px-2 text-right text-xs font-normal text-muted-foreground">
                  State
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {flows.map((flow) => {
                const isSelected = selectedFlowId === flow.id
                const state = flowState(flow.status)
                return (
                  <TableRow
                    key={flow.id}
                    tabIndex={0}
                    data-state={isSelected ? "selected" : undefined}
                    onClick={() => {
                      logUiAction("flow-row", {
                        id: flow.id,
                        src: flow.src,
                        dst: flow.dst,
                      })
                      onSelectFlow(flow)
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault()
                        logUiAction("flow-row", {
                          id: flow.id,
                          src: flow.src,
                          dst: flow.dst,
                        })
                        onSelectFlow(flow)
                      }
                    }}
                    className={`h-11 cursor-pointer border-border transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-[#4da3ff]/60 focus-visible:outline-none focus-visible:ring-inset ${
                      isSelected
                        ? "bg-[#232325] shadow-[inset_2px_0_0_#4da3ff] hover:bg-[#232325]"
                        : "hover:bg-[#1f1f22]"
                    }`}
                  >
                    <TableCell className="px-2 py-2">
                      <div className="text-[13px] font-medium text-foreground">
                        {flow.src} → {flow.dst}
                      </div>
                      <div className="font-mono text-xs text-muted-foreground">
                        {flow.path.length > 0
                          ? `${flow.id} · ${flow.path.length} nodes`
                          : `${flow.id} · discovering`}
                      </div>
                    </TableCell>
                    <TableCell className="px-2 py-2 text-right font-mono text-[13px] tabular-nums text-[#a1a1a6]">
                      {flow.hops > 0 ? flow.hops : "—"}
                    </TableCell>
                    <TableCell className="px-2 py-2 text-right font-mono text-[13px] tabular-nums text-foreground">
                      {formatLatencyMs(flow.latency_ms)}
                    </TableCell>
                    <TableCell className="px-2 py-2 text-right">
                      <span className="inline-flex items-center justify-end gap-1.5 text-xs text-[#a1a1a6]">
                        <span
                          className={`size-1.5 shrink-0 rounded-full ${state.dotClass}`}
                        />
                        {state.label}
                      </span>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  )
}
