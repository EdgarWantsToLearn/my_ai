import { motion } from 'framer-motion'
import { Zap, AlertCircle } from 'lucide-react'
import { SPRING, TOOL_META } from '@/src/lib/constants'
import type { ToolMsg, ToolIcon } from '@/src/types'

export function ToolCard({ msg }: { msg: ToolMsg }) {
  const { label, Icon } = TOOL_META[msg.name] ?? {
    label: msg.name, Icon: Zap as ToolIcon, accent: '',
  }
  const preview = msg.detail
    ? msg.detail.length > 72 ? msg.detail.slice(0, 72) + '…' : msg.detail
    : undefined

  return (
    <motion.div
      initial={{ opacity: 0, x: -8 }}
      animate={{ opacity: 1, x: 0 }}
      transition={SPRING}
      className="flex items-center gap-2 ml-11 py-2 px-3 rounded-lg text-xs max-w-[calc(100%-2.75rem)] text-muted border border-white/[0.10] bg-white/[0.04] min-w-0"
    >
      {/* Icon */}
      <div className="flex-shrink-0">
        {msg.success
          ? <Icon size={11} className="text-muted" />
          : <AlertCircle size={11} className="text-red-500/70" />
        }
      </div>

      {/* Label + preview */}
      <span className="text-muted flex-shrink-0">{label}</span>
      {preview && <span className="truncate text-muted" title={msg.detail}>{preview}</span>}

      {/* Status dot */}
      <span className={`ml-auto flex-shrink-0 text-[11px] ${msg.success ? 'text-emerald-300' : 'text-red-400'}`}>{msg.success ? 'Done' : 'Failed'}</span>
    </motion.div>
  )
}

