import { motion } from 'framer-motion'
import { MessageSquare } from 'lucide-react'
import { SPRING } from '@/src/lib/constants'
import type { InputMsg } from '@/src/types'

export function InputPromptCard({ msg }: { msg: InputMsg }) {
  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.97, y: 8 }}
      animate={{ opacity: 1, scale: 1, y: 0 }}
      transition={SPRING}
      className="ml-11 rounded-xl overflow-hidden border border-amber-500/28 bg-amber-500/7 max-w-[calc(100%-2.75rem)]"
      
    >
      <div className="flex items-center gap-2 px-4 py-2 border-b border-amber-500/15 bg-amber-500/6">
        <MessageSquare size={12} className="text-amber-400" />
        <span className="text-xs font-semibold text-amber-400 uppercase tracking-wider">
          Agent needs clarification
        </span>
      </div>
      <p className="px-4 py-3 text-base text-foreground leading-7 break-words [overflow-wrap:anywhere]">{msg.question}</p>
    </motion.div>
  )
}

