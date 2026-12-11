'use client'

import { useState, useEffect, useRef } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { ArrowUp, RefreshCw, MessageSquare, PanelLeft, PanelLeftClose, Menu, Square } from 'lucide-react'
import { SPRING } from '@/src/lib/constants'
import { useAgent } from '@/src/hooks/useAgent'
import { useConversations } from '@/src/hooks/useConversations'
import { Sidebar } from '@/src/components/Sidebar'
import { AiMessage } from '@/src/components/AiMessage'
import { UserMessage } from '@/src/components/UserMessage'
import { ToolCard } from '@/src/components/ToolCard'
import { InputPromptCard } from '@/src/components/InputPromptCard'
import { ErrorCard } from '@/src/components/ErrorCard'
import { MemoryPanel } from '@/src/components/MemoryPanel'
import { StatusPill } from '@/src/components/StatusPill'
import { ThinkingRow } from '@/src/components/ThinkingRow'

// ── Presentation helpers (no state, no side-effects) ──────────────────────────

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

// 4-pointed sparkle — matches the Claude logo mark silhouette.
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

// ── Page ──────────────────────────────────────────────────────────────────────

export default function ChatPage() {
  const [greeting, setGreeting] = useState('')
  const [isMemoryOpen, setIsMemoryOpen] = useState(false)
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
      // Desktop → open sidebar by default; mobile → keep closed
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
    messages, input, setInput, memoryFacts, memoryError,
    requestMemories, editMemory, forgetMemory,
    wsStatus, agentStatus, wsTelemetry, canSend,
    handleSend, handleInterrupt, handleReset, loadConversation,
    textareaRef, bottomRef, messagesContainerRef,
  } = useAgent()

  const { conversations, saveConversation, deleteConversation } = useConversations()

  // Track the active conversation id across renders for the auto-save effect
  const activeConvIdRef = useRef<string | null>(null)
  activeConvIdRef.current = activeConvId

  // ── Auto-save when agent goes idle and there are AI messages ──────────────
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

  // ── New conversation ───────────────────────────────────────────────────────
  const handleNew = () => {
    saveConversation(messages, activeConvId)
    setActiveConvId(null)
    handleReset()
    if (isMobile) setIsSidebarOpen(false)
  }

  // ── Select past conversation ───────────────────────────────────────────────
  const handleSelectConv = (conv: { id: string; messages: Parameters<typeof loadConversation>[0] }) => {
    saveConversation(messages, activeConvId)
    loadConversation(conv.messages)
    setActiveConvId(conv.id)
    if (isMobile) setIsSidebarOpen(false)
  }


  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 120)}px`
  }, [input, textareaRef])

  // Auto-scroll to the latest message whenever messages change.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, bottomRef])
  const showCenteredComposer = messages.length === 0
  const mobileTopInset = 'env(safe-area-inset-top)'
  const mobileBottomInset = 'env(safe-area-inset-bottom)'

  return (
    /*
     * Three-layer depth model (matches globals.css tokens):
     *   bg-base     #1a1917  ← page canvas / message area
     *   bg-surface  #242220  ← header + input bar (one step lighter)
     *   bg-elevated #2d2b29  ← textarea, cards (two steps lighter)
     */
    <div className="flex flex-row h-[100dvh] md:h-screen w-[100vw] max-w-none bg-base overflow-hidden">

      {/*
       * Single <Sidebar> handles both modes internally:
       *   mobile  → fixed inset-y-0 left-0 z-50, animates translateX
       *   desktop → flex-shrink-0 in-flow,        animates width
       */}
      <Sidebar
        isOpen={isSidebarOpen}
        isMobile={isMobile}
        conversations={conversations}
        activeId={activeConvId}
        onSelect={handleSelectConv}
        onDelete={(id) => {
          deleteConversation(id)
          if (activeConvId === id) {
            setActiveConvId(null)
            handleReset()
          }
        }}
        onNew={handleNew}
      />

      {/* Backdrop — mobile only, below the drawer (z-40), above the chat (z-10) */}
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


      {/* ── Main column ──────────────────────────────────────────────────────── */}
      <div className="flex flex-col flex-1 min-w-0 min-h-0 relative">

        {isMemoryOpen && <MemoryPanel facts={memoryFacts} error={memoryError} onRefresh={requestMemories} onEdit={editMemory} onForget={forgetMemory} onClose={() => setIsMemoryOpen(false)} />}

        {/* ── Mobile header — rendered via JS state, not CSS breakpoints ──────── */}
        {/*    CSS md: breakpoints are unreliable without a viewport meta tag    */}
        {isMobile && (
          <header className="flex flex-shrink-0 items-center justify-between
                             px-3 h-14 z-20
                             pt-[env(safe-area-inset-top)]
                             min-h-[calc(56px+env(safe-area-inset-top))]
                             border-b border-white/[0.06] bg-surface">

            <div className="flex items-center gap-1 min-w-0">
              <button
                onClick={() => setIsSidebarOpen(true)}
                title="Open sidebar"
                className="w-8 h-8 rounded-lg flex items-center justify-center
                           text-muted hover:text-foreground hover:bg-white/[0.06]
                           transition-colors duration-150"
              >
                <Menu size={16} />
              </button>

              <div className="w-px h-4 bg-white/[0.08] mx-1" />
              <StarburstIcon size={14} />
              <span className="text-xs font-medium text-foreground tracking-tight ml-1 truncate">
                Gnosis
              </span>
            </div>

            <div className="flex items-center gap-1">
              <div className="scale-[0.92] origin-right">
                <StatusPill wsStatus={wsStatus} agentStatus={agentStatus} telemetry={wsTelemetry} />
              </div>
              <button onClick={() => { setIsMemoryOpen(true); requestMemories() }} className="text-xs text-muted" title="Project memory">Memory</button>
              <button
                onClick={handleReset}
                title="Reset conversation"
                className="w-8 h-8 rounded-lg flex items-center justify-center
                           text-hint hover:text-muted hover:bg-white/[0.05]
                           transition-colors duration-150"
              >
                <RefreshCw size={12} />
              </button>
            </div>
          </header>
        )}

        {/* ── Desktop header ─────────────────────────────────────────────────── */}
        {!isMobile && (
        <header className="flex flex-shrink-0 items-center justify-between px-3 h-[52px] z-20 border-b border-white/[0.06] bg-surface">

          <div className="flex items-center gap-1">

            {/* ── Sidebar toggle ── */}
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
              Gnosis
            </span>
          </div>

          <div className="flex items-center gap-2">
            <StatusPill wsStatus={wsStatus} agentStatus={agentStatus} telemetry={wsTelemetry} />
            <button onClick={() => { setIsMemoryOpen(true); requestMemories() }} className="text-xs text-muted" title="Project memory">Memory</button>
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

        {/* ── Message list ──────────────────────────────────────────────────── */}
        <div ref={messagesContainerRef} className="flex-1 overflow-y-auto px-4 pt-6 pb-8 md:pb-6 z-10 relative">

          {/* ── Welcome / empty state ── */}
          {messages.length === 0 && (
            <motion.div
              initial={{ opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.08, ...SPRING }}
              className={`flex flex-col items-center justify-center min-h-full text-center gap-7 ${showCenteredComposer ? 'pb-[30vh] md:pb-52 -translate-y-2 md:-translate-y-6' : 'pb-10'}` }
            >
              {/* Starburst accent mark */}
              <StarburstIcon size={44} />

              {/* Serif greeting */}
              <div className="space-y-2.5">
                <h1 className="font-serif text-[clamp(3.2rem,13vw,4.5rem)] md:text-[2.75rem] leading-[1.02] font-normal text-foreground">
                  {greeting}
                </h1>
                <p className="text-[clamp(1rem,4.8vw,1.2rem)] md:text-sm text-hint max-w-[22rem] leading-relaxed mx-auto">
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

          {/* ── Message rows ── */}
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

        {/* ── Input bar ─────────────────────────────────────────────────────── */}
        <div
          className={
            showCenteredComposer
              ? 'absolute inset-x-0 bottom-0 top-[52px] md:top-0 z-20 px-4 flex items-end justify-center md:pb-48 pointer-events-none'
              : 'flex-shrink-0 px-4 pb-6 pt-4 z-20 bg-surface'
          }
          style={
            showCenteredComposer && isMobile
              ? { top: `calc(56px + ${mobileTopInset})`, paddingBottom: `calc(22px + ${mobileBottomInset})` }
              : undefined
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
              className={`bg-elevated border border-white/[0.10] ${showCenteredComposer && isMobile ? 'rounded-[30px]' : 'rounded-2xl'}`}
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
                           px-5 pt-4 pb-3 md:pb-2 pr-6"
                style={{
                  height: showCenteredComposer && isMobile ? '152px' : '52px',
                  minHeight: showCenteredComposer && isMobile ? '152px' : '52px',
                  maxHeight: showCenteredComposer && isMobile ? '180px' : '120px',
                }}
              />

              {/* Bottom toolbar */}
              <div className="flex items-center justify-end px-3 pb-3">
                <AnimatePresence mode="wait" initial={false}>
                  {(agentStatus === 'thinking' || agentStatus === 'streaming') && messages.length > 0 ? (
                    <motion.button
                      key="stop"
                      onClick={handleInterrupt}
                      initial={{ scale: 0.7, opacity: 0 }}
                      animate={{ scale: 1, opacity: 1 }}
                      exit={{ scale: 0.7, opacity: 0 }}
                      transition={{ duration: 0.12 }}
                      whileHover={{ scale: 1.08 }}
                      whileTap={{ scale: 0.92 }}
                      title="Stop"
                      className="w-8 h-8 rounded-full flex items-center justify-center cursor-pointer transition-colors duration-200 bg-white/[0.08] border border-white/[0.14] hover:bg-red-500/20 hover:border-red-500/30"
                    >
                      <Square size={11} className="text-muted fill-current" />
                    </motion.button>
                  ) : (
                    <motion.button
                      key="send"
                      onClick={handleSend}
                      disabled={!canSend}
                      initial={{ scale: 0.7, opacity: 0 }}
                      animate={{ scale: 1, opacity: 1 }}
                      exit={{ scale: 0.7, opacity: 0 }}
                      transition={{ duration: 0.12 }}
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
                  )}
                </AnimatePresence>
              </div>
            </div>

          </div>

        </div>

      </div>

    </div>
  )
}


















