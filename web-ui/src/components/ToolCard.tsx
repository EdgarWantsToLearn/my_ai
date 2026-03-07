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
      className="flex items-center gap-2 ml-11 py-1 px-2.5 rounded-lg text-xs max-w-[92%] md:max-w-[68%] text-hint border border-white/[0.06] bg-white/[0.03] min-w-0"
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
      {preview && <span className="truncate text-hint">{preview}</span>}

      {/* Status dot */}
      <span className={`ml-auto flex-shrink-0 w-1.5 h-1.5 rounded-full ${msg.success ? 'bg-white/20' : 'bg-red-500/50'}`} />
    </motion.div>
  )
}

