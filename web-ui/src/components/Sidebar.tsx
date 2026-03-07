'use client'

import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { SquarePen, Trash2 } from 'lucide-react'
import type { ConversationRecord } from '@/src/types'

const EASE: [number, number, number, number] = [0.4, 0, 0.2, 1]
const DURATION = 0.24

const mobileVariants = {
  open: { x: 0 },
  closed: { x: '-100%' },
}

const MOCK_CONVERSATIONS: ConversationRecord[] = [
  { id: 'mock-1', title: 'React Setup Details', ts: 0, messages: [] },
  { id: 'mock-2', title: 'Python bug fix in parser', ts: 0, messages: [] },
  { id: 'mock-3', title: 'Docker Compose config', ts: 0, messages: [] },
  { id: 'mock-4', title: 'Tailwind v4 migration notes', ts: 0, messages: [] },
  { id: 'mock-5', title: 'Fix WebSocket reconnect loop', ts: 0, messages: [] },
]

function relativeTime(ts: number): string {
  if (ts <= 0) return 'recent'
  const diff = Date.now() - ts
  const mins = Math.floor(diff / 60_000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.floor(mins / 60)
  if (hrs < 24) return `${hrs}h ago`
  return `${Math.floor(hrs / 24)}d ago`
}

interface SidebarProps {
  isOpen: boolean
  isMobile: boolean
  conversations: ConversationRecord[]
  activeId: string | null
  onSelect: (c: ConversationRecord) => void
  onDelete: (id: string) => void
  onNew: () => void
}

function SidebarContent({
  onNew,
  displayList,
  activeId,
  onSelect,
  onDelete,
}: {
  onNew: () => void
  displayList: ConversationRecord[]
  activeId: string | null
  onSelect: (c: ConversationRecord) => void
  onDelete: (id: string) => void
}) {
  return (
    <div className="w-[260px] h-full flex flex-col">
      <div className="flex-shrink-0 px-3 pt-4 pb-3">
        <button
          onClick={onNew}
          className="
            w-full flex items-center justify-center gap-2
            px-4 py-2 rounded-lg
            text-sm font-medium text-muted
            border border-[rgba(255,255,255,0.08)]
            bg-white/[0.03]
            hover:text-foreground hover:bg-white/[0.07] hover:border-[rgba(255,255,255,0.13)]
            transition-all duration-150
          "
        >
          <SquarePen size={13} strokeWidth={1.8} />
          New Chat
        </button>
      </div>

      <div style={{ borderTop: '1px solid rgba(255,255,255,0.08)' }} className="mx-3 mb-2" />

      <p
        className="px-4 pb-1.5 text-[10px] font-medium uppercase tracking-widest"
        style={{ color: 'rgba(255,255,255,0.22)' }}
      >
        Recents
      </p>

      <div className="flex-1 overflow-y-auto pb-4">
        {displayList.map((conv) => {
          const isActive = activeId === conv.id
          return (
            <div
              key={conv.id}
              onClick={() => onSelect(conv)}
              className={`
                group relative flex items-start gap-2
                px-3 py-2.5 mx-2 rounded-lg
                cursor-pointer select-none
                transition-colors duration-150
                ${isActive ? 'bg-white/[0.07]' : 'hover:bg-white/[0.05]'}
              `}
            >
              {isActive && (
                <span
                  className="absolute left-0 top-1/2 -translate-y-1/2 w-0.5 h-4 rounded-full"
                  style={{ background: 'var(--accent)' }}
                />
              )}

              <div className="flex-1 min-w-0 pl-1">
                <p
                  className={`
                  text-xs truncate leading-snug transition-colors duration-150
                  ${isActive ? 'text-foreground' : 'text-muted group-hover:text-foreground'}
                `}
                >
                  {conv.title}
                </p>
                <p className="text-[10px] mt-0.5" style={{ color: 'rgba(255,255,255,0.25)' }}>
                  {relativeTime(conv.ts)}
                </p>
              </div>

              <button
                onClick={(e) => {
                  e.stopPropagation()
                  onDelete(conv.id)
                }}
                title="Delete"
                className="flex-shrink-0 mt-0.5
                           opacity-0 group-hover:opacity-100
                           transition-opacity duration-150
                           text-hint hover:text-foreground"
              >
                <Trash2 size={11} />
              </button>
            </div>
          )
        })}
      </div>
    </div>
  )
}

export function Sidebar({
  isOpen,
  isMobile,
  conversations,
  activeId,
  onSelect,
  onDelete,
  onNew,
}: SidebarProps) {
  const [mounted, setMounted] = useState(false)

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setMounted(true)
  }, [])

  const displayList = mounted && conversations.length > 0 ? conversations : MOCK_CONVERSATIONS
  const contentProps = { onNew, displayList, activeId, onSelect, onDelete }

  if (isMobile) {
    return (
      <motion.aside
        initial={false}
        variants={mobileVariants}
        animate={isOpen ? 'open' : 'closed'}
        transition={{ ease: EASE, duration: DURATION }}
        className="fixed inset-y-0 left-0 z-50 w-[260px] bg-sidebar"
        style={{ borderRight: '1px solid rgba(255,255,255,0.08)' }}
      >
        <SidebarContent {...contentProps} />
      </motion.aside>
    )
  }

  return (
    <motion.aside
      initial={false}
      variants={mobileVariants}
      animate={isOpen ? 'open' : 'closed'}
      transition={{ ease: EASE, duration: DURATION }}
      className="fixed top-[52px] bottom-0 left-0 z-30 w-[260px] bg-sidebar"
      style={{ borderRight: '1px solid rgba(255,255,255,0.08)' }}
    >
      <motion.div
        animate={{ opacity: isOpen ? 1 : 0 }}
        transition={{ ease: EASE, duration: DURATION * 0.7, delay: isOpen ? 0.08 : 0 }}
      >
        <SidebarContent {...contentProps} />
      </motion.div>
    </motion.aside>
  )
}

