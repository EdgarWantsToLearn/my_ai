'use client'

import { useState, useEffect, useRef } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { ArrowUp, RefreshCw, MessageSquare, PanelLeft, PanelLeftClose, Menu, SquarePen } from 'lucide-react'
import { SPRING } from '@/src/lib/constants'
import { useAgent } from '@/src/hooks/useAgent'
import { useConversations } from '@/src/hooks/useConversations'
import { Sidebar } from '@/src/components/Sidebar'
import { AiMessage } from '@/src/components/AiMessage'
import { UserMessage } from '@/src/components/UserMessage'
import { ToolCard } from '@/src/components/ToolCard'
import { InputPromptCard } from '@/src/components/InputPromptCard'
import { ErrorCard } from '@/src/components/ErrorCard'
import { StatusPill } from '@/src/components/StatusPill'
import { ThinkingRow } from '@/src/components/ThinkingRow'

// â”€â”€ Presentation helpers (no state, no side-effects) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function timeGreeting() {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening'
}

const QUICK_ACTIONS = [
  { label: '</> Code',  prompt: 'Write a Python function that ' },
  { label: 'Write',    prompt: 'Write a technical document about ' },
  { label: 'Learn',    prompt: 'Explain how ' },
  { label: 'Analyze',  prompt: 'Analyze the project structure and describe what each module does' },
  { label: 'Debug',    prompt: 'Help me debug: ' },
]

// 4-pointed sparkle â€” matches the Claude logo mark silhouette.
function StarburstIcon({ size = 36 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 36 36"
      fill="none"
      aria-hidden
    >
      <path
        d="M18 0 C12 8,8 12,0 18 C8 24,12 28,18 36 C24 28,28 24,36 18 C28 12,24 8,18 0 Z"
        fill="var(--accent)"
      />
    </svg>
  )
}

// â”€â”€ Page â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

export default function ChatPage() {
  const [greeting, setGreeting] = useState('')
  useEffect(() => { setGreeting(timeGreeting()) }, [])

  // Whether the viewport is below the lg breakpoint (< 1024 px).
  // Starts false so the SSR/first-paint uses the desktop (non-overlay) path;
  // after mount the effect corrects it. Since the sidebar starts closed in
  // both modes, there is no visible flash.
  const [isMobile, setIsMobile] = useState(false)
  const [isSidebarOpen, setIsSidebarOpen] = useState(false)

  useEffect(() => {
    const mq = window.matchMedia('(max-width: 1023px)')

    const apply = (mobile: boolean) => {
      setIsMobile(mobile)
      // Desktop â†’ open sidebar by default; mobile â†’ keep closed
      if (!mobile) setIsSidebarOpen(true)
      else setIsSidebarOpen(false)
    }

    apply(mq.matches) // run once on mount

    const handler = (e: MediaQueryListEvent) => apply(e.matches)
    mq.addEventListener('change', handler)
    return () => mq.removeEventListener('change', handler)
  }, [])

  const [activeConvId, setActiveConvId] = useState<string | null>(null)

  const {
    messages, input, setInput,
    wsStatus, agentStatus, canSend,
    handleSend, handleReset, loadConversation,
    textareaRef, bottomRef,
  } = useAgent()

  const { conversations, saveConversation, deleteConversation } = useConversations()

  // Track the active conversation id across renders for the auto-save effect
  const activeConvIdRef = useRef<string | null>(null)
  activeConvIdRef.current = activeConvId

  // â”€â”€ Auto-save when agent goes idle and there are AI messages â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  useEffect(() => {
    if (agentStatus !== 'idle') return
    const hasAi = messages.some((m) => m.kind === 'ai')
    if (!hasAi) return
    const newId = saveConversation(messages, activeConvIdRef.current)
    if (newId && !activeConvIdRef.current) {
      setActiveConvId(newId)
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentStatus, messages])

  // â”€â”€ New conversation â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  const handleNew = () => {
    saveConversation(messages, activeConvId)
    setActiveConvId(null)
    handleReset()
    if (isMobile) setIsSidebarOpen(false)
  }

  // â”€â”€ Select past conversation â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  const handleSelectConv = (conv: { id: string; messages: Parameters<typeof loadConversation>[0] }) => {
    saveConversation(messages, activeConvId)
    loadConversation(conv.messages)
    setActiveConvId(conv.id)
    if (isMobile) setIsSidebarOpen(false)
  }

  const showCenteredComposer = messages.length === 0

  return (
    /*
     * Three-layer depth model (matches globals.css tokens):
     *   bg-base     #1a1917  â† page canvas / message area
     *   bg-surface  #242220  â† header + input bar (one step lighter)
     *   bg-elevated #2d2b29  â† textarea, cards (two steps lighter)
     */
    <div className="flex flex-row h-screen bg-base overflow-hidden">

      {/*
       * Single <Sidebar> handles both modes internally:
       *   mobile  â†’ fixed inset-y-0 left-0 z-50, animates translateX
       *   desktop â†’ flex-shrink-0 in-flow,        animates width
       */}
      <Sidebar
        isOpen={isSidebarOpen}
        isMobile={isMobile}
        conversations={conversations}
        activeId={activeConvId}
        onSelect={handleSelectConv}
        onDelete={deleteConversation}
        onNew={handleNew}
      />

      {/* Backdrop â€” mobile only, below the drawer (z-40), above the chat (z-10) */}
      <AnimatePresence>
        {isMobile && isSidebarOpen && (
          <motion.div
            key="sidebar-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="fixed inset-0 z-40 bg-black/50"
            onClick={() => setIsSidebarOpen(false)}
            aria-hidden
          />
        )}
      </AnimatePresence>

      {/* Mobile fallback toggle: keeps sidebar reachable on all devices */}
      <AnimatePresence>
        {isMobile && !isSidebarOpen && (
          <motion.button
            key="mobile-sidebar-fab"
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 10 }}
            transition={{ duration: 0.18 }}
            onClick={() => setIsSidebarOpen(true)}
            title="Open sidebar"
            aria-label="Open sidebar"
            className="fixed left-3 top-3 z-[45] w-11 h-11 rounded-full
                       flex items-center justify-center
                       bg-sidebar text-foreground border border-white/[0.14]
                       shadow-[var(--shadow-primary)]"
          >
            <Menu size={19} />
          </motion.button>
        )}
      </AnimatePresence>

      {/* â”€â”€ Main column â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */}
      <div className="flex flex-col flex-1 min-w-0">

        {/* â”€â”€ Mobile header â€” rendered via JS state, not CSS breakpoints â”€â”€â”€â”€â”€â”€â”€â”€ */}
        {/*    CSS md: breakpoints are unreliable without a viewport meta tag    */}
        {isMobile && (
          <div className="flex flex-shrink-0 items-center justify-between
                          px-2 h-[52px] z-20
                          border-b border-white/[0.06] bg-surface">

            {/* Hamburger â€” opens the sidebar drawer */}
            <button
              onClick={() => setIsSidebarOpen(true)}
              title="Open sidebar"
              className="w-10 h-10 flex items-center justify-center rounded-xl
                         text-foreground hover:bg-white/[0.07]
                         transition-colors duration-150"
            >
              <Menu size={20} />
            </button>

            <span className="text-sm font-medium text-foreground tracking-tight">
              AI Agent
            </span>

            <button
              onClick={handleNew}
              title="New chat"
              className="w-10 h-10 flex items-center justify-center rounded-xl
                         text-foreground hover:bg-white/[0.07]
                         transition-colors duration-150"
            >
              <SquarePen size={17} strokeWidth={1.8} />
            </button>
          </div>
        )}

        {/* â”€â”€ Desktop header â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */}
        {!isMobile && (
        <header className="flex flex-shrink-0 items-center justify-between px-3 h-[52px] z-20 border-b border-white/[0.06] bg-surface">

          <div className="flex items-center gap-1">

            {/* â”€â”€ Sidebar toggle â”€â”€ */}
            <motion.button
              onClick={() => setIsSidebarOpen((v) => !v)}
              title={isSidebarOpen ? 'Close sidebar' : 'Open sidebar'}
              whileTap={{ scale: 0.84 }}
              transition={{ duration: 0.1 }}
              className="relative w-8 h-8 rounded-lg flex items-center justify-center
                         text-muted hover:text-foreground hover:bg-white/[0.06]
                         transition-colors duration-150"
            >
              <AnimatePresence mode="wait" initial={false}>
                {isSidebarOpen ? (
                  <motion.span
                    key="close"
                    initial={{ opacity: 0, scale: 0.65 }}
                    animate={{ opacity: 1, scale: 1 }}
                    exit={{ opacity: 0, scale: 0.65 }}
                    transition={{ duration: 0.13, ease: 'easeOut' }}
                    className="absolute inset-0 flex items-center justify-center"
                  >
                    <PanelLeftClose size={15} />
                  </motion.span>
                ) : (
                  <motion.span
                    key="open"
                    initial={{ opacity: 0, scale: 0.65 }}
                    animate={{ opacity: 1, scale: 1 }}
                    exit={{ opacity: 0, scale: 0.65 }}
                    transition={{ duration: 0.13, ease: 'easeOut' }}
                    className="absolute inset-0 flex items-center justify-center"
                  >
                    <PanelLeft size={15} />
                  </motion.span>
                )}
              </AnimatePresence>
            </motion.button>

            <div className="w-px h-4 bg-white/[0.08] mx-1.5" />

            <StarburstIcon size={18} />
            <span className="text-sm font-medium text-foreground tracking-tight ml-1.5">
              AI Agent
            </span>
          </div>

          <div className="flex items-center gap-2">
            <StatusPill wsStatus={wsStatus} agentStatus={agentStatus} />
            <button
              onClick={handleReset}
              title="Reset conversation"
              className="w-8 h-8 rounded-lg flex items-center justify-center text-hint hover:text-muted hover:bg-white/[0.05] transition-colors duration-150"
            >
              <RefreshCw size={13} />
            </button>
          </div>
        </header>
        )}

        {/* â”€â”€ Message list â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */}
        <div className="flex-1 overflow-y-auto px-4 py-6 z-10 relative">

          {/* â”€â”€ Welcome / empty state â”€â”€ */}
          {messages.length === 0 && (
            <motion.div
              initial={{ opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.08, ...SPRING }}
              className={`flex flex-col items-center justify-center min-h-full text-center gap-7 ${showCenteredComposer ? 'pb-44 md:pb-52 -translate-y-6' : 'pb-10'}`}
            >
              {/* Starburst accent mark */}
              <StarburstIcon size={44} />

              {/* Serif greeting */}
              <div className="space-y-2.5">
                <h1 className="font-serif text-[2.75rem] leading-[1.05] font-normal text-foreground">
                  {greeting}
                </h1>
                <p className="text-sm text-hint max-w-[22rem] leading-relaxed mx-auto">
                  Your autonomous coding agent - ready to&nbsp;build, debug,
                  and&nbsp;explore.
                </p>
              </div>

              {/* Quick-action pill buttons */}
              <div className="flex flex-wrap gap-2 justify-center max-w-sm">
                {QUICK_ACTIONS.map((a) => (
                  <button
                    key={a.label}
                    onClick={() => setInput(a.prompt)}
                    className="px-4 py-1.5 rounded-full text-sm text-muted
                               border border-white/10
                               hover:text-foreground hover:border-white/[0.18] hover:bg-white/[0.04]
                               transition-all duration-150"
                  >
                    {a.label}
                  </button>
                ))}
              </div>
            </motion.div>
          )}

          {/* â”€â”€ Message rows â”€â”€ */}
          <div className="flex flex-col gap-4">
            <AnimatePresence initial={false}>
              {messages.map((msg) => (
                <div key={msg.id}>
                  {msg.kind === 'user'  && <UserMessage    msg={msg} />}
                  {msg.kind === 'ai'   && <AiMessage       msg={msg} />}
                  {msg.kind === 'tool' && <ToolCard         msg={msg} />}
                  {msg.kind === 'input'&& <InputPromptCard msg={msg} />}
                  {msg.kind === 'error'&& <ErrorCard        msg={msg} />}
                </div>
              ))}
            </AnimatePresence>

            <AnimatePresence>
              {agentStatus === 'thinking' && <ThinkingRow key="thinking" />}
            </AnimatePresence>
          </div>

          <div ref={bottomRef} />
        </div>

        {/* â”€â”€ Input bar â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ */}
        <motion.div
          layout
          transition={{ duration: 0.28, ease: 'easeInOut' }}
          className={
            showCenteredComposer
              ? 'absolute inset-0 z-20 px-4 flex items-end justify-center pb-40 md:pb-48 pointer-events-none'
              : 'flex-shrink-0 px-4 pb-6 pt-4 z-20 bg-surface'
          }
        >

          {/* Needs-input banner */}
          <AnimatePresence>
            {agentStatus === 'needs_input' && (
              <motion.div
                key="banner"
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: 4 }}
                transition={{ duration: 0.18 }}
                className="max-w-3xl mx-auto
                           flex items-center gap-2 mb-3 px-3 py-1.5 rounded-lg
                           text-xs text-amber-400
                           bg-amber-500/[0.07] border border-amber-500/20"
              >
                <MessageSquare size={11} />
                <span>Replying to agent&apos;s question - type your answer below</span>
              </motion.div>
            )}
          </AnimatePresence>

          {/* Floating composer panel */}
          <div className={`max-w-3xl mx-auto ${showCenteredComposer ? 'w-full pointer-events-auto' : ''}`}>
            <div
              className="rounded-2xl bg-elevated border border-white/[0.10]"
              style={{ boxShadow: 'var(--shadow-primary-lg)' }}
            >
              <textarea
                ref={textareaRef}
                value={input}
                onChange={(e) => {
                  setInput(e.target.value)
                  const el = e.target
                  el.style.height = 'auto'
                  el.style.height = `${Math.min(el.scrollHeight, 120)}px`
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    handleSend()
                  }
                }}
                placeholder={
                  agentStatus === 'needs_input' ? 'Type your reply to the agent...'
                    : wsStatus !== 'connected'  ? 'Connecting to agent server...'
                    : 'How can I help you today?'
                }
                disabled={wsStatus !== 'connected'}
                rows={1}
                className="w-full bg-transparent text-sm text-foreground
                           placeholder:text-hint
                           outline-none resize-none leading-relaxed
                           disabled:opacity-40
                           px-5 pt-4 pb-2"
                style={{ height: '52px', minHeight: '52px', maxHeight: '120px' }}
              />

              {/* Bottom toolbar */}
              <div className="flex items-center justify-end px-3 pb-3">
                <motion.button
                  onClick={handleSend}
                  disabled={!canSend}
                  whileHover={canSend ? { scale: 1.08 } : {}}
                  whileTap={canSend ? { scale: 0.92 } : {}}
                  className={`w-8 h-8 rounded-full flex items-center justify-center transition-all duration-200 ${
                    canSend
                      ? 'bg-primary cursor-pointer'
                      : 'bg-white/[0.06] cursor-not-allowed'
                  }`}
                  style={{ boxShadow: canSend ? 'var(--shadow-send)' : 'none' }}
                >
                  <ArrowUp
                    size={15}
                    strokeWidth={2.5}
                    className={canSend ? 'text-white' : 'text-hint'}
                  />
                </motion.button>
              </div>
            </div>

          </div>

        </motion.div>

      </div>

    </div>
  )
}








