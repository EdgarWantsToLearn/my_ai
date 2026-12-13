import { motion } from 'framer-motion'
import { AlertCircle } from 'lucide-react'
import { SPRING } from '@/src/lib/constants'
import type { ErrorMsg } from '@/src/types'

export function ErrorCard({ msg }: { msg: ErrorMsg }) {
  const isBreaker = msg.reason === 'circuit_breaker'
  return (
    <motion.div
      initial={{ opacity: 0, x: -16 }}
      animate={{ opacity: 1, x: 0 }}
      transition={SPRING}
      className="ml-11 rounded-xl px-4 py-3 text-sm bg-red-500/8 border border-red-500/20 max-w-[calc(100%-2.75rem)]"
      
    >
      <div className="flex items-center gap-2 mb-1.5">
        <AlertCircle size={13} className="text-red-400 flex-shrink-0" />
        <span className="text-xs font-bold text-red-400 uppercase tracking-wide">
          {isBreaker ? 'Circuit breaker tripped' : 'Error'}
        </span>
      </div>
      <p className="text-sm text-foreground leading-relaxed break-words [overflow-wrap:anywhere]">{msg.text}</p>
      {isBreaker && (
        <p className="text-xs text-slate-600 mt-1.5">History cleared — you can start a new task.</p>
      )}
    </motion.div>
  )
}

