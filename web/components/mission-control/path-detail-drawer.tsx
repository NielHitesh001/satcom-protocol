"use client"

import { X } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { logUiAction } from "@/lib/dev-log"
import type { FlowRecord } from "@/lib/types"

interface PathDetailDrawerProps {
  flow: FlowRecord | null
  onClose: () => void
}

function formatLatencyMs(val: number | null): string {
  if (val === null || !Number.isFinite(val)) return "—"
  if (val > 0 && val < 0.05) return "<0.1 ms"
  return `${val.toFixed(1)} ms`
}

export function PathDetailDrawer({ flow, onClose }: PathDetailDrawerProps) {
  if (!flow) {
    return (
      <div className="flex flex-1 flex-col rounded-[16px] border border-border bg-[#19191b] p-5">
        <h2 className="mb-2 text-sm font-medium text-foreground">Link budget</h2>
        <p className="text-[13px] text-muted-foreground">
          Select a flow or terminal to inspect its hop-by-hop RF link budget
        </p>
      </div>
    )
  }

  const hops = flow.hop_details ?? []

  return (
    <div className="flex flex-1 flex-col rounded-[16px] border border-border bg-[#19191b] p-5">
      <div className="mb-3 flex items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-baseline gap-2">
          <h2 className="text-sm font-medium text-foreground">
            Link budget · {flow.id}
          </h2>
          <span className="font-mono text-xs tabular-nums text-[#a1a1a6]">
            {flow.hops > 0 ? `${flow.hops} hops` : "no path"}
            {flow.latency_ms !== null
              ? ` · ${formatLatencyMs(flow.latency_ms)}`
              : ""}
          </span>
        </div>
        <Button
          size="icon-xs"
          variant="ghost"
          onClick={() => {
            logUiAction("close-path-drawer")
            onClose()
          }}
          aria-label="Clear link budget selection"
          className="text-muted-foreground hover:text-foreground"
        >
          <X className="size-4" strokeWidth={1.5} />
        </Button>
      </div>

      {flow.path.length >= 2 ? (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-1.5 rounded-[8px] border border-border bg-[#0f0f10] px-3 py-2 font-mono text-xs text-foreground">
            {flow.path.map((node, idx) => (
              <span
                key={`${node}-${idx}`}
                className="flex items-center gap-1.5"
              >
                <span>{node}</span>
                {idx < flow.path.length - 1 && (
                  <span className="text-muted-foreground">→</span>
                )}
              </span>
            ))}
          </div>

          {hops.length > 0 && (
            <div className="max-h-56 overflow-y-auto">
              <Table className="table-fixed">
                <TableHeader>
                  <TableRow className="border-border hover:bg-transparent">
                    <TableHead className="h-8 w-[44%] px-1.5 text-xs font-normal text-muted-foreground">
                      Segment
                    </TableHead>
                    <TableHead className="h-8 w-[20%] px-1.5 text-right text-xs font-normal text-muted-foreground">
                      Range
                    </TableHead>
                    <TableHead className="h-8 w-[16%] px-1.5 text-right text-xs font-normal text-muted-foreground">
                      Elev
                    </TableHead>
                    <TableHead className="h-8 w-[20%] px-1.5 text-right text-xs font-normal text-muted-foreground">
                      Delay
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {hops.map((h, i) => (
                    <TableRow
                      key={`${h.from}-${h.to}-${i}`}
                      className="border-border font-mono text-xs tabular-nums hover:bg-[#1f1f22]"
                    >
                      <TableCell className="px-1.5 py-2 whitespace-normal text-foreground">
                        <div className="leading-snug">
                          <span className="text-foreground">{h.from}</span>
                          <span className="text-muted-foreground"> →</span>
                        </div>
                        <div className="leading-snug text-[#a1a1a6]">
                          {h.to}
                        </div>
                      </TableCell>
                      <TableCell className="px-1.5 py-2 text-right align-middle text-[#a1a1a6]">
                        {Math.round(h.range_km).toLocaleString()} km
                      </TableCell>
                      <TableCell className="px-1.5 py-2 text-right align-middle text-[#a1a1a6]">
                        {h.elevation_deg !== null
                          ? `${h.elevation_deg.toFixed(1)}°`
                          : "ISL"}
                      </TableCell>
                      <TableCell className="px-1.5 py-2 text-right align-middle text-foreground">
                        {formatLatencyMs(h.delay_ms)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </div>
      ) : (
        <p className="text-[13px] text-muted-foreground">
          No end-to-end route installed at this simulation timestamp. Waiting
          for visibility or route discovery
        </p>
      )}
    </div>
  )
}
