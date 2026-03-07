import { motion } from 'framer-motion'
import { Loader2 } from 'lucide-react'
import type { WsStatus, AgentStatus, WsTelemetry } from '@/src/types'

export function StatusPill({
  wsStatus,
  agentStatus,
  telemetry,
}: {
  wsStatus: WsStatus
  agentStatus: AgentStatus
  telemetry?: WsTelemetry
}) {
  if (wsStatus === 'connecting') {
    return (
      <div className="flex items-center gap-1.5 px-3 py-1 rounded-full text-xs text-slate-500 bg-white/4 border border-white/8">
        <Loader2 size={10} className="animate-spin" />
        Connecting...
      </div>
    )
  }

  if (wsStatus === 'disconnected') {
    return (
      <div className="flex items-center gap-1.5 px-3 py-1 rounded-full text-xs text-red-400 bg-red-500/8 border border-red-500/20">
        <span className="w-1.5 h-1.5 rounded-full bg-red-500" />
        Disconnected
      </div>
    )
  }

  const active = agentStatus !== 'idle'
  const connectHint = telemetry?.lastConnectMs != null
    ? `${telemetry.lastConnectMs}ms - retry ${telemetry.reconnectAttempts}`
    : undefined

  const labels: Record<AgentStatus, string> = {
    idle: 'Ready',
    thinking: 'Thinking...',
    streaming: 'Responding...',
    needs_input: 'Awaiting input',
  }

  return (
    <div
      title={connectHint}
      className={`flex items-center gap-1.5 px-3 py-1 rounded-full text-xs transition-all duration-500 ${
      active
        ? 'bg-primary/12 border border-primary/30 text-indigo-300'
        : 'bg-emerald-500/8 border border-emerald-500/20 text-emerald-300'
    }`}
    >
      <motion.span
        className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${active ? 'bg-indigo-400' : 'bg-emerald-500'}`}
        animate={active ? { opacity: [1, 0.3, 1] } : { opacity: 1 }}
        transition={{ duration: 1.3, repeat: Infinity }}
      />
      {labels[agentStatus]}
      {agentStatus === 'idle' && telemetry?.lastConnectMs != null && (
        <span className="text-[10px] opacity-70 ml-1">{telemetry.lastConnectMs}ms</span>
      )}
    </div>
  )
}
