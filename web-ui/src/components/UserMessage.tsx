import { motion } from 'framer-motion'
import { SPRING } from '@/src/lib/constants'
import type { UserMsg } from '@/src/types'

export function UserMessage({ msg }: { msg: UserMsg }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 14, x: 10 }}
      animate={{ opacity: 1, y: 0, x: 0 }}
      transition={SPRING}
      className="flex justify-end"
    >
      <div className="max-w-[92%] md:max-w-[80%] rounded-2xl rounded-tr-sm px-4 py-3 text-sm text-foreground whitespace-pre-wrap leading-relaxed break-words [overflow-wrap:anywhere] bg-elevated border border-white/[0.08]">
        {msg.text}
      </div>
    </motion.div>
  )
}

