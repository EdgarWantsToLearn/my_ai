'use client'

import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { motion } from 'framer-motion'
import { Archive, Download, MoreHorizontal, Pin, Search, Settings2, Share2, SquarePen, Trash2 } from 'lucide-react'
import type { ConversationRecord } from '@/src/types'
import { filterConversations } from '@/src/lib/conversationUtils'
import { downloadConversation, shareConversation } from '@/src/lib/conversationExport'

const EASE: [number, number, number, number] = [0.4, 0, 0.2, 1]
const DESKTOP_SIDEBAR_WIDTH = 260
const MOBILE_SIDEBAR_WIDTH = '82vw'
const DURATION = 0.18

const mobileVariants = {
  open: { x: 0 },
  closed: { x: '-100%' },
}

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
  onOpenSettings: () => void
  onUpdateConversation: (id: string, patch: Partial<Pick<ConversationRecord, 'title' | 'pinned' | 'archived'>>) => void
}

function SidebarContent({
  onNew,
  onOpenSettings,
  onUpdateConversation,
  displayList,
  activeId,
  onSelect,
  onDelete,
}: {
  onNew: () => void
  onOpenSettings: () => void
  onUpdateConversation: (id: string, patch: Partial<Pick<ConversationRecord, 'title' | 'pinned' | 'archived'>>) => void
  displayList: ConversationRecord[]
  activeId: string | null
  onSelect: (c: ConversationRecord) => void
  onDelete: (id: string) => void
}) {
  const [query, setQuery] = useState('')
  const [showArchived, setShowArchived] = useState(false)
  const [openMenuId, setOpenMenuId] = useState<string | null>(null)
  const [menuPosition, setMenuPosition] = useState({ left: 0, top: 0 })
  const [notice, setNotice] = useState('')
  const selectedConversation = displayList.find((conversation) => conversation.id === openMenuId)
  useEffect(() => {
    if (!openMenuId) return
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpenMenuId(null) }
    const closeOnOutsideClick = (event: MouseEvent) => {
      if (!(event.target instanceof Element) || !event.target.closest('.app-conversation-menu, [aria-label^="More options:"]')) setOpenMenuId(null)
    }
    document.addEventListener('keydown', closeOnEscape)
    document.addEventListener('mousedown', closeOnOutsideClick)
    return () => {
      document.removeEventListener('keydown', closeOnEscape)
      document.removeEventListener('mousedown', closeOnOutsideClick)
    }
  }, [openMenuId])
  const visibleList = filterConversations(displayList, query)
    .filter((conversation) => query.trim() ? true : Boolean(conversation.archived) === showArchived)
    .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)) || b.ts - a.ts)
  return (
    <div className="w-full h-full flex flex-col">
      <div className="flex-shrink-0 px-3 pt-4 pb-3">
        <button
          onClick={onNew}
          className="app-new-chat
            w-full flex items-center justify-center gap-2
            px-4 min-h-11 rounded-lg
            text-sm font-medium text-foreground
            border border-[rgba(255,255,255,0.08)]
            bg-white/[0.03]
            hover:text-foreground hover:bg-white/[0.07] hover:border-[rgba(255,255,255,0.13)]
            transition-all duration-150
          "
        >
          <SquarePen size={16} strokeWidth={1.8} />
          New Chat
        </button>
        <button
          onClick={onOpenSettings}
          className="app-settings-link mt-2 w-full min-h-11 flex items-center gap-3 rounded-xl px-4 text-sm text-muted transition-colors hover:text-foreground"
        >
          <Settings2 size={17} strokeWidth={1.8} />
          Settings
        </button>
      </div>

      <div className="app-sidebar-divider mx-3 mb-2" />
      {notice && <p role="status" className="px-4 pb-2 text-xs text-muted">{notice}</p>}

      <label className="app-sidebar-search mx-3 mb-3 flex min-h-11 items-center gap-2 rounded-xl px-3 text-muted">
        <Search size={16} aria-hidden="true" />
        <input value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Search conversations" placeholder="Search conversations" className="min-w-0 w-full bg-transparent text-sm text-foreground outline-none placeholder:text-hint" />
      </label>

      <p
        className="px-4 pb-1.5 text-xs font-medium uppercase tracking-wider text-muted"
      >
        {showArchived ? 'Archived' : 'Recents'}
      </p>
      <button type="button" className="mx-3 mb-2 min-h-11 rounded-lg px-2 text-left text-xs text-muted hover:text-foreground" onClick={() => setShowArchived((value) => !value)}>{showArchived ? 'Show recents' : 'Show archived'}</button>

      <div className="flex-1 overflow-y-auto pb-4">
        {visibleList.length === 0 && (
          <p className="px-4 py-2 text-sm text-muted">{query ? 'No matching chats' : showArchived ? 'No archived chats' : 'No chats yet'}</p>
        )}

        {visibleList.map((conv) => {
          const isActive = activeId === conv.id
          return (
            <div
              key={conv.id}
              className={`
                app-conversation group relative flex items-center gap-1
                px-2 mx-2 rounded-lg
                transition-colors duration-150
                ${isActive ? 'bg-primary/[0.12] border border-primary/20' : 'border border-transparent hover:bg-white/[0.05]'}
              `}
            >
              {isActive && (
                <span
                  className="absolute left-0 top-1/2 -translate-y-1/2 w-0.5 h-4 rounded-full"
                  style={{ background: 'var(--accent)' }}
                />
              )}

              <button
                type="button"
                onClick={() => onSelect(conv)}
                aria-current={isActive ? 'page' : undefined}
                aria-label={`Open conversation: ${conv.title}`}
                className="flex-1 min-w-0 pl-1 py-2.5 text-left rounded-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
              >
                <p
                  className={`
                  text-sm truncate leading-snug transition-colors duration-150
                  ${isActive ? 'text-foreground' : 'text-muted group-hover:text-foreground'}
                `}
                >
                  {conv.pinned ? '📌 ' : ''}{conv.title}
                </p>
                <p className="text-xs mt-1 text-hint">
                  {relativeTime(conv.ts)}
                </p>
              </button>

              <button type="button" aria-label={`More options: ${conv.title}`} aria-expanded={openMenuId === conv.id} onClick={(event) => {
                const rect = event.currentTarget.getBoundingClientRect()
                setMenuPosition({ left: Math.max(8, Math.min(rect.right - 190, window.innerWidth - 198)), top: Math.max(8, Math.min(rect.bottom + 4, window.innerHeight - 288)) })
                setOpenMenuId(openMenuId === conv.id ? null : conv.id)
              }} className="flex-shrink-0 min-w-11 min-h-11 rounded-md flex items-center justify-center text-muted hover:text-foreground"><MoreHorizontal size={17} /></button>
              <button
                onClick={(e) => {
                  e.stopPropagation()
                  onDelete(conv.id)
                }}
                title="Delete"
                aria-label={`Delete conversation: ${conv.title}`}
                className="flex-shrink-0 min-w-11 min-h-11 rounded-md
                           flex items-center justify-center
                           opacity-70 hover:opacity-100
                           transition-all duration-150
                           text-muted hover:text-foreground hover:bg-white/[0.06]"
              >
                <Trash2 size={15} />
              </button>
            </div>
          )
        })}
      </div>
      {selectedConversation && createPortal(<div role="menu" aria-label={`Actions for ${selectedConversation.title}`} className="app-conversation-menu fixed z-[80] w-[190px] rounded-xl p-1 shadow-xl" style={menuPosition}>
        <button type="button" role="menuitem" onClick={() => { const title = window.prompt('Rename conversation', selectedConversation.title)?.trim(); if (title) onUpdateConversation(selectedConversation.id, { title: title.slice(0, 80) }); setOpenMenuId(null) }} className="w-full min-h-11 rounded-lg px-3 text-left text-sm hover:bg-primary/10">Rename</button>
        <button type="button" role="menuitem" onClick={() => { onUpdateConversation(selectedConversation.id, { pinned: !selectedConversation.pinned }); setOpenMenuId(null) }} className="w-full min-h-11 flex items-center gap-2 rounded-lg px-3 text-left text-sm hover:bg-primary/10"><Pin size={14} />{selectedConversation.pinned ? 'Unpin' : 'Pin'}</button>
        <button type="button" role="menuitem" onClick={() => { onUpdateConversation(selectedConversation.id, { archived: !selectedConversation.archived }); setOpenMenuId(null) }} className="w-full min-h-11 flex items-center gap-2 rounded-lg px-3 text-left text-sm hover:bg-primary/10"><Archive size={14} />{selectedConversation.archived ? 'Unarchive' : 'Archive'}</button>
        <button type="button" role="menuitem" onClick={() => { downloadConversation(selectedConversation, 'md'); setOpenMenuId(null) }} className="w-full min-h-11 flex items-center gap-2 rounded-lg px-3 text-left text-sm hover:bg-primary/10"><Download size={14} />Export Markdown</button>
        <button type="button" role="menuitem" onClick={() => { downloadConversation(selectedConversation, 'json'); setOpenMenuId(null) }} className="w-full min-h-11 flex items-center gap-2 rounded-lg px-3 text-left text-sm hover:bg-primary/10"><Download size={14} />Export JSON</button>
        <button type="button" role="menuitem" onClick={() => { void shareConversation(selectedConversation).then(setNotice).catch((error: unknown) => { if (!(error instanceof DOMException && error.name === 'AbortError')) setNotice('Could not share this conversation') }); setOpenMenuId(null) }} className="w-full min-h-11 flex items-center gap-2 rounded-lg px-3 text-left text-sm hover:bg-primary/10"><Share2 size={14} />Share text</button>
      </div>, document.body, `conversation-menu-${selectedConversation.id}`)}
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
  onOpenSettings,
  onUpdateConversation,
}: SidebarProps) {
  const [mounted, setMounted] = useState(false)

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setMounted(true)
  }, [])

  const displayList = mounted ? conversations : []
  const contentProps = { onNew, onOpenSettings, onUpdateConversation, displayList, activeId, onSelect, onDelete }

  if (isMobile) {
    return (
      <motion.aside
        initial={false}
        variants={mobileVariants}
        animate={isOpen ? 'open' : 'closed'}
        transition={{ ease: EASE, duration: DURATION }}
        aria-label="Conversations"
        aria-hidden={!isOpen}
        inert={!isOpen}
        className="app-sidebar fixed inset-y-0 left-0 z-50 max-w-[320px] min-w-[250px] bg-sidebar"
        style={{
          width: MOBILE_SIDEBAR_WIDTH,
        }}
      >
        <SidebarContent {...contentProps} />
      </motion.aside>
    )
  }

  return (
    <motion.aside
      initial={false}
      animate={{ width: isOpen ? DESKTOP_SIDEBAR_WIDTH : 0 }}
      transition={{ ease: EASE, duration: DURATION }}
      aria-label="Conversations"
      aria-hidden={!isOpen}
      inert={!isOpen}
      className="app-sidebar relative z-20 h-full flex-shrink-0 overflow-hidden bg-sidebar"
    >
      <motion.div
        animate={{ opacity: isOpen ? 1 : 0 }}
        transition={{ ease: EASE, duration: DURATION * 0.7, delay: isOpen ? 0.08 : 0 }}
        className="h-full"
      >
        <SidebarContent {...contentProps} />
      </motion.div>
    </motion.aside>
  )
}
