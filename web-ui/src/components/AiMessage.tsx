import { motion } from 'framer-motion'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { SPRING } from '@/src/lib/constants'
import { getDisplayText, extractPlan } from '@/src/lib/utils'
import { TypingDots } from './TypingDots'
import { PlanCard } from './PlanCard'
import { MD } from './CodeBlock'
import type { AiMsg } from '@/src/types'

// Small 4-pointed starburst to match the page header mark
function AvatarMark() {
  return (
    <svg width="16" height="16" viewBox="0 0 36 36" fill="none" aria-hidden>
      <path
        d="M18 0 C12 8,8 12,0 18 C8 24,12 28,18 36 C24 28,28 24,36 18 C28 12,24 8,18 0 Z"
        fill="var(--accent)"
      />
    </svg>
  )
}

export function AiMessage({ msg }: { msg: AiMsg }) {
  const plan = msg.streaming ? null : extractPlan(msg.text)
  const displayText = getDisplayText(msg.text, msg.streaming)

  // When all content is inside <thinking> tags and there is no plan,
  // fall back to showing the thinking content rather than returning null.
  const thinkingFallback =
    !displayText && !plan && !msg.streaming
      ? (msg.text.match(/<thinking>([\s\S]*?)<\/thinking>/)?.[1]?.trim() ?? '')
      : ''

  const isEmpty = !displayText && !plan && !thinkingFallback

  if (isEmpty && !msg.streaming) return null

  const bodyText = displayText || thinkingFallback

  return (
    <motion.div
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={SPRING}
      className="flex gap-3 w-full max-w-full md:max-w-[88%] min-w-0"
    >
      {/* Avatar — small starburst, no background */}
      <div className="flex-shrink-0 w-8 h-8 flex items-center justify-center mt-0.5">
        <AvatarMark />
      </div>

      {/* Content sits directly on the page background */}
      <div className="flex-1 min-w-0 pt-1 break-words [overflow-wrap:anywhere]">
        {plan && <PlanCard planText={plan} />}

        {bodyText
          ? <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD}>{bodyText}</ReactMarkdown>
          : msg.streaming
            ? <span className="text-hint italic text-sm">Thinking…</span>
            : null
        }

        {msg.streaming && <TypingDots />}
      </div>
    </motion.div>
  )
}

