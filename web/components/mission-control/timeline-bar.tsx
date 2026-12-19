"use client"

import { Pause, Play, RotateCw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Slider } from "@/components/ui/slider"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import type { RunPhase } from "@/hooks/use-simulation-stream"
import { logUiAction } from "@/lib/dev-log"

const SPEEDS = [1, 5, 20, 60] as const

interface TimelineBarProps {
  playheadTime: number
  maxTime: number
  frameCount: number
  currentIndex: number
  totalSteps: number
  runPhase: RunPhase
  isPlaying: boolean
  playbackSpeed: number
  onTogglePlay: () => void
  onReplay: () => void
  onScrub: (t: number) => void
  onSpeedChange: (speed: number) => void
}

export function TimelineBar({
  playheadTime,
  maxTime,
  frameCount,
  currentIndex,
  totalSteps,
  runPhase,
  isPlaying,
  playbackSpeed,
  onTogglePlay,
  onReplay,
  onScrub,
  onSpeedChange,
}: TimelineBarProps) {
  const hasFrames = frameCount > 0
  const canReplay = runPhase === "done" && hasFrames
  const speedDisabled = runPhase === "idle"
  const sliderMax = Math.max(maxTime, 1)

  return (
    <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-border pt-4">
      <div className="flex items-center gap-2">
        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                size="icon-sm"
                variant="outline"
                onClick={() => {
                  logUiAction("timeline-play-pause", { wasPlaying: isPlaying })
                  onTogglePlay()
                }}
                disabled={!hasFrames}
                aria-label={isPlaying ? "Pause playback" : "Play playback"}
              >
                {isPlaying ? (
                  <Pause className="size-4" strokeWidth={1.5} />
                ) : (
                  <Play className="size-4" strokeWidth={1.5} />
                )}
              </Button>
            }
          />
          <TooltipContent>
            {isPlaying ? "Pause playback" : "Resume playback"}
          </TooltipContent>
        </Tooltip>

        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  logUiAction("replay-button")
                  onReplay()
                }}
                disabled={!canReplay}
                aria-label="Replay completed simulation from start"
              >
                <RotateCw className="size-4" strokeWidth={1.5} />
                Replay
              </Button>
            }
          />
          <TooltipContent>
            {canReplay
              ? "Replay buffered frames from t = 0 s"
              : "Available after a simulation run completes"}
          </TooltipContent>
        </Tooltip>
      </div>

      <div className="flex min-w-48 flex-1 items-center gap-3">
        <span className="w-16 shrink-0 font-mono text-xs tabular-nums text-foreground">
          {playheadTime.toFixed(1)} s
        </span>
        <Slider
          value={[Math.min(playheadTime, sliderMax)]}
          min={0}
          max={sliderMax}
          step={0.5}
          disabled={!hasFrames}
          aria-label="Simulation timeline scrubber"
          onValueChange={(val) => {
            const next = Array.isArray(val) ? val[0] : val
            if (typeof next === "number" && Number.isFinite(next)) {
              logUiAction("timeline-scrub", { t: next })
              onScrub(next)
            }
          }}
          className="flex-1"
        />
        <span className="w-24 shrink-0 text-right font-mono text-xs tabular-nums text-muted-foreground">
          Step {hasFrames ? currentIndex + 1 : 0} of {totalSteps || frameCount}
        </span>
      </div>

      <div
        className="flex items-center gap-1 rounded-[10px] border border-border bg-[#0f0f10] p-1"
        role="group"
        aria-label="Playback speed"
      >
        {SPEEDS.map((spd) => {
          const active = playbackSpeed === spd
          return (
            <button
              key={spd}
              type="button"
              disabled={speedDisabled}
              aria-label={`Set playback speed to ${spd}x`}
              aria-pressed={active}
              onClick={() => {
                logUiAction("speed-button", { speed: spd })
                onSpeedChange(spd)
              }}
              className={`h-6 rounded-[6px] px-2 font-mono text-xs tabular-nums transition-colors duration-150 ease-[cubic-bezier(0.22,1,0.36,1)] disabled:pointer-events-none disabled:opacity-45 ${
                active
                  ? "bg-[#232325] text-foreground shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {spd}×
            </button>
          )
        })}
      </div>
    </div>
  )
}
