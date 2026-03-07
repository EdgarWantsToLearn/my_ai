'use client'

import { useState, useEffect } from 'react'
import { motion } from 'framer-motion'
import { SquarePen, Trash2 } from 'lucide-react'
import type { ConversationRecord } from '@/src/types'

// ── Animation ────────────────────────────────────────────────────────────────
const EASE: [number, number, number, number] = [0.4, 0, 0.2, 1]
const DURATION = 0.24

// Mobile:  slide-in/out via translateX — natural drawer feel, GPU composited
// Desktop: width expand/collapse    — pushes the main column, no overlap
const mobileVariants = {
  open:   { x: 0 },
  closed: { x: '-100%' },
}
const desktopVariants = {
  open:   { width: 260 },
  closed: { width: 0 },
}

// ── Mock data ─────────────────────────────────────────────────────────────────
// Static offsets only — Date.now() is resolved inside useEffect (client-only)
// so the server and client render identical HTML (both see an empty list until
// the effect fires, avoiding the hydration mismatch).
const MOCK_ITEMS: { id: string; title: string; offsetMs: number }[] = [
  { id: 'mock-1', title: 'React Setup Details',          offsetMs: 4 * 60_000      },
  { id: 'mock-2', title: 'Python bug fix in parser',     offsetMs: 2 * 3_600_000   },
  { id: 'mock-3', title: 'Docker Compose config',        offsetMs: 1 * 86_400_000  },
  { id: 'mock-4', title: 'Tailwind v4 migration notes',  offsetMs: 3 * 86_400_000  },
  { id: 'mock-5', title: 'Fix WebSocket reconnect loop', offsetMs: 7 * 86_400_000  },
]

// ── Helpers ───────────────────────────────────────────────────────────────────
function relativeTime(ts: number): string {
  const diff = Date.now() - ts
  const mins = Math.floor(diff / 60_000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.floor(mins / 60)
  if (hrs < 24) return `${hrs}h ago`
  return `${Math.floor(hrs / 24)}d ago`
}

// ── Types ─────────────────────────────────────────────────────────────────────
interface SidebarProps {
  isOpen: boolean
  isMobile: boolean
  conversations: ConversationRecord[]
  activeId: string | null
  onSelect: (c: ConversationRecord) => void
  onDelete: (id: string) => void
  onNew: () => void
}

// ── Inner content — shared between both layout modes ──────────────────────────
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

      {/* New Chat button */}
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

      {/* Divider */}
      <div style={{ borderTop: '1px solid rgba(255,255,255,0.08)' }} className="mx-3 mb-2" />

      {/* Section label */}
      <p
        className="px-4 pb-1.5 text-[10px] font-medium uppercase tracking-widest"
        style={{ color: 'rgba(255,255,255,0.22)' }}
      >
        Recents
      </p>

      {/* Conversation list */}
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
              {/* Active accent bar */}
              {isActive && (
                <span
                  className="absolute left-0 top-1/2 -translate-y-1/2 w-0.5 h-4 rounded-full"
                  style={{ background: 'var(--accent)' }}
                />
              )}

              <div className="flex-1 min-w-0 pl-1">
                <p className={`
                  text-xs truncate leading-snug transition-colors duration-150
                  ${isActive ? 'text-foreground' : 'text-muted group-hover:text-foreground'}
                `}>
                  {conv.title}
                </p>
                <p className="text-[10px] mt-0.5" style={{ color: 'rgba(255,255,255,0.25)' }}>
                  {relativeTime(conv.ts)}
                </p>
              </div>

              {/* Delete — reveal on row hover */}
              <button
                onClick={(e) => { e.stopPropagation(); onDelete(conv.id) }}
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

// ── Component ─────────────────────────────────────────────────────────────────
export function Sidebar({
  isOpen,
  isMobile,
  conversations,
  activeId,
  onSelect,
  onDelete,
  onNew,
}: SidebarProps) {
  // Resolve mock timestamps on the client only (inside useEffect) so that the
  // server and client both render an empty list on first pass — no mismatch.
  const [mockConversations, setMockConversations] = useState<ConversationRecord[]>([])
  useEffect(() => {
    const t = Date.now()
    setMockConversations(
      MOCK_ITEMS.map((item) => ({
        id: item.id,
        title: item.title,
        ts: t - item.offsetMs,
        messages: [],
      }))
    )
  }, [])

  const displayList = conversations.length > 0 ? conversations : mockConversations
  const contentProps = { onNew, displayList, activeId, onSelect, onDelete }

  // ── Mobile: fixed drawer, slides in/out via translateX ────────────────────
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

  // ── Desktop: in-flow, width expands/collapses to push main column ─────────
  return (
    <motion.aside
      variants={desktopVariants}
      animate={isOpen ? 'open' : 'closed'}
      transition={{ ease: EASE, duration: DURATION }}
      className="flex-shrink-0 overflow-hidden h-full bg-sidebar"
      style={{ borderRight: '1px solid rgba(255,255,255,0.08)' }}
    >
      {/* Opacity fades content in after the panel starts expanding */}
      <motion.div
        animate={{ opacity: isOpen ? 1 : 0 }}
        transition={{ ease: EASE, duration: DURATION * 0.7, delay: isOpen ? 0.08 : 0 }}
      >
        <SidebarContent {...contentProps} />
      </motion.div>
    </motion.aside>
  )
}
