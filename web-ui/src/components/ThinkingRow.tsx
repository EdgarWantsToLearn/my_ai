import { motion } from 'framer-motion'
import { Bot } from 'lucide-react'
import { SPRING } from '@/src/lib/constants'
import { TypingDots } from './TypingDots'

export function ThinkingRow() {
  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -4 }}
      transition={SPRING}
      className="flex gap-3 items-center max-w-[60%]"
    >
      <div className="flex-shrink-0 w-8 h-8 rounded-full flex items-center justify-center bg-gradient-primary">
        <Bot size={14} className="text-white" />
      </div>
      <div className="px-4 py-3 rounded-2xl rounded-tl-sm text-sm bg-white/4 border border-white/8">
        <span className="text-slate-500 italic">Thinking</span>
        <TypingDots />
      </div>
    </motion.div>
  )
}
