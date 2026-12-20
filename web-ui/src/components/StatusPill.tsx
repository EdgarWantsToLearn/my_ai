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
      <div className="app-status">
        <Loader2 size={10} className="animate-spin" />
        {telemetry?.reconnectAttempts ? 'Reconnecting...' : 'Connecting...'}
      </div>
    )
  }

  if (wsStatus === 'disconnected') {
    return (
      <div className="app-status">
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
    idle: 'Connected',
    thinking: 'Thinking...',
    streaming: 'Responding...',
    needs_input: 'Awaiting input',
  }

  return (
    <div
      title={connectHint}
      className="app-status"
    >
      <motion.span
        className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${active ? 'bg-primary' : 'bg-emerald-500'}`}
        animate={active ? { opacity: [1, 0.3, 1] } : { opacity: 1 }}
        transition={{ duration: 1.3, repeat: Infinity }}
      />
      {labels[agentStatus]}
    </div>
  )
}
