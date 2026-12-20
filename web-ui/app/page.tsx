'use client'

import { useState, useEffect, useRef } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { ArrowUp, BookOpen, RotateCcw, MessageSquare, PanelLeft, ChevronDown, Code, Feather, GraduationCap, MoreHorizontal, Square, Moon, Sun, Paperclip } from 'lucide-react'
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
import { BrandMark } from '@/src/components/BrandMark'
import { SettingsDialog } from '@/src/components/SettingsDialog'
import { readTextAttachment, TEXT_ATTACHMENT_ACCEPT } from '@/src/lib/textAttachment'

// ── Presentation helpers (no state, no side-effects) ──────────────────────────

const QUICK_ACTIONS = [
  { label: 'Code', Icon: Code,  prompt: 'Write a Python function that ' },
  { label: 'Write', Icon: Feather, prompt: 'Write a technical document about ' },
  { label: 'Learn', Icon: GraduationCap, prompt: 'Explain how ' },
]
const MORE_ACTIONS = [
  { label: 'Analyze project', prompt: 'Analyze the project structure and describe what each module does' },
]

// ── Page ──────────────────────────────────────────────────────────────────────

export default function ChatPage() {
  const [isMemoryOpen, setIsMemoryOpen] = useState(false)
  const [isSettingsOpen, setIsSettingsOpen] = useState(false)
  const [showMoreActions, setShowMoreActions] = useState(false)
  const [attachmentNotice, setAttachmentNotice] = useState('')
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [theme, setTheme] = useState<'light' | 'dark'>('light')
  const [compact, setCompact] = useState(false)
  useEffect(() => {
    const saved = window.localStorage.getItem('gnosis-theme')
    const next = saved === 'dark' ? 'dark' : 'light'
    document.documentElement.dataset.theme = next
    const savedCompact = window.localStorage.getItem('gnosis-compact') === 'true'
    document.documentElement.dataset.density = savedCompact ? 'compact' : 'comfortable'
    const frame = requestAnimationFrame(() => { setTheme(next); setCompact(savedCompact) })
    return () => cancelAnimationFrame(frame)
  }, [])
  const changeTheme = (next: 'light' | 'dark') => {
    setTheme(next)
    document.documentElement.dataset.theme = next
    window.localStorage.setItem('gnosis-theme', next)
  }
  const toggleTheme = () => changeTheme(theme === 'light' ? 'dark' : 'light')
  const changeCompact = (next: boolean) => {
    setCompact(next)
    document.documentElement.dataset.density = next ? 'compact' : 'comfortable'
    window.localStorage.setItem('gnosis-compact', String(next))
  }

  // Whether the viewport is below the lg breakpoint (< 1024 px).
  // Starts false so the SSR/first-paint uses the desktop (non-overlay) path;
  // after mount the effect corrects it. Since the sidebar starts closed in
  // both modes, there is no visible flash.
  const [isMobile, setIsMobile] = useState(false)
  const [isSidebarOpen, setIsSidebarOpen] = useState(false)

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setIsMemoryOpen(false)
        if (isMobile) setIsSidebarOpen(false)
      }
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [isMobile])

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
    wsStatus, agentStatus, wsTelemetry, canSend, retryConnection,
    handleSend, editUserMessage, askAgain, handleInterrupt, handleReset, loadConversation,
    textareaRef, bottomRef, messagesContainerRef,
  } = useAgent()

  const { conversations, saveConversation, deleteConversation, deletedConversation, undoDelete, updateConversation } = useConversations()

  // Track the active conversation id across renders for the auto-save effect
  const activeConvIdRef = useRef<string | null>(null)

  // ── Auto-save when agent goes idle and there are AI messages ──────────────
  useEffect(() => {
    if (agentStatus !== 'idle') return
    const hasAi = messages.some((m) => m.kind === 'ai')
    if (!hasAi) return
    const newId = saveConversation(messages, activeConvIdRef.current)
    if (newId && !activeConvIdRef.current) {
      activeConvIdRef.current = newId
      setActiveConvId(newId)
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentStatus, messages])

  // ── New conversation ───────────────────────────────────────────────────────
  const handleNew = () => {
    saveConversation(messages, activeConvId)
    activeConvIdRef.current = null
    setActiveConvId(null)
    handleReset()
    if (isMobile) setIsSidebarOpen(false)
  }

  const handleClear = () => {
    saveConversation(messages, activeConvId)
    activeConvIdRef.current = null
    setActiveConvId(null)
    handleReset()
  }

  const handleQuickAction = (prompt: string) => {
    if (input.trim()) return
    setInput(prompt)
    textareaRef.current?.focus()
  }

  const addTextFile = async (file: File | undefined) => {
    if (!file) return
    try {
      const attachment = await readTextAttachment(file)
      setInput((current) => current ? `${current}\n\n${attachment}` : attachment)
      setAttachmentNotice(`${file.name} added to your draft`)
      textareaRef.current?.focus()
    } catch (error) {
      setAttachmentNotice(error instanceof Error ? error.message : 'Could not read the file.')
    }
  }

  // ── Select past conversation ───────────────────────────────────────────────
  const handleSelectConv = (conv: { id: string; messages: Parameters<typeof loadConversation>[0] }) => {
    saveConversation(messages, activeConvId)
    activeConvIdRef.current = conv.id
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

  return (
    /*
     * Three-layer depth model (matches globals.css tokens):
     *   bg-base     #1a1917  ← page canvas / message area
     *   bg-surface  #242220  ← header + input bar (one step lighter)
     *   bg-elevated #2d2b29  ← textarea, cards (two steps lighter)
     */
    <div className="app-shell flex flex-row h-[100dvh] w-[100vw] max-w-none bg-base overflow-hidden">

      {/*
       * Single <Sidebar> handles both modes internally:
       *   mobile  → fixed inset-y-0 left-0 z-50, animates translateX
       *   desktop → flex-shrink-0 in-flow,        animates width
       */}
      <Sidebar
        isOpen={isSidebarOpen}
        onClose={() => setIsSidebarOpen(false)}
        isMobile={isMobile}
        conversations={conversations}
        activeId={activeConvId}
        onSelect={handleSelectConv}
        onDelete={(id) => {
          deleteConversation(id)
          if (activeConvId === id) {
            activeConvIdRef.current = null
            setActiveConvId(null)
            handleReset()
          }
        }}
        onNew={handleNew}
        onUpdateConversation={updateConversation}
        onOpenSettings={() => {
          if (isMobile) setIsSidebarOpen(false)
          setIsSettingsOpen(true)
        }}
      />
      {isSettingsOpen && <SettingsDialog onClose={() => setIsSettingsOpen(false)} theme={theme} onThemeChange={changeTheme} compact={compact} onCompactChange={changeCompact} />}
      {deletedConversation && (
        <div role="status" className="fixed bottom-4 left-4 z-[60] flex items-center gap-3 rounded-xl border border-white/10 bg-elevated px-4 py-3 text-sm text-foreground shadow-lg">
          Conversation deleted.
          <button onClick={undoDelete} className="min-h-11 px-2 font-medium text-primary hover:underline">Undo</button>
        </div>
      )}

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
      <div className="app-main flex flex-col flex-1 min-w-0 min-h-0 relative">

        {isMemoryOpen && <MemoryPanel facts={memoryFacts} error={memoryError} onRefresh={requestMemories} onEdit={editMemory} onForget={forgetMemory} onClose={() => setIsMemoryOpen(false)} />}

        <header className="app-header">
          {(!isSidebarOpen || isMobile) && (
            <>
              <button onClick={() => setIsSidebarOpen(true)} aria-label="Open sidebar" aria-expanded={isSidebarOpen}>
                <PanelLeft size={20} />
              </button>
              <BrandMark size={30} />
              <span className="app-brand">Gnosis</span>
            </>
          )}
          <StatusPill wsStatus={wsStatus} agentStatus={agentStatus} telemetry={wsTelemetry} />
          <button onClick={() => { setIsMemoryOpen(true); requestMemories() }} title="Project memory" aria-label="Project memory" aria-expanded={isMemoryOpen}>
            <BookOpen size={23} /><span className="hidden md:inline">Memory</span>
          </button>
          <button onClick={toggleTheme} aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} mode`}>
            {theme === 'light' ? <Moon size={23} /> : <Sun size={23} />}
          </button>
          <button onClick={handleClear} title="Clear chat and start a new conversation" aria-label="Clear chat and start a new conversation">
            <RotateCcw size={23} />
          </button>
        </header>

        <div ref={messagesContainerRef} hidden={showCenteredComposer} className="app-messages flex-1 overflow-y-auto px-4 py-6">
          {/* ── Message rows ── */}
          <div className="mx-auto flex w-full max-w-3xl flex-col gap-5">
            <AnimatePresence initial={false}>
              {messages.map((msg) => (
                <div key={msg.id}>
                  {msg.kind === 'user'  && <UserMessage    msg={msg} onEdit={(text) => editUserMessage(msg.id, text)} onUseInNewChat={() => { handleNew(); setInput(msg.text) }} />}
                  {msg.kind === 'ai'   && <AiMessage       msg={msg} onAskAgain={() => { const previous = messages.slice(0, messages.indexOf(msg)).reverse().find((item) => item.kind === 'user'); if (previous?.kind === 'user') askAgain(previous.text) }} canAskAgain={wsStatus === 'connected' && agentStatus === 'idle'} />}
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
        <div className={showCenteredComposer ? 'app-input-wrap app-home' : 'app-input-wrap'}>
          {showCenteredComposer && <h1 className="app-welcome-title">Welcome to Gnosis</h1>}

          {wsStatus === 'disconnected' && (
            <div role="alert" className="pointer-events-auto w-full max-w-3xl mx-auto mb-3 flex items-center justify-between gap-3 rounded-lg border border-red-500/20 bg-red-500/[0.07] px-3 py-2 text-sm text-red-300">
              <span>Connection lost. Your text remains on this page.</span>
              <button onClick={retryConnection} className="shrink-0 min-h-11 rounded-md border border-red-500/30 px-3 font-medium hover:bg-red-500/10">Retry</button>
            </div>
          )}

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
          <div className="app-input-stack">
            <div className="app-composer">
              <textarea
                aria-label="Message to agent"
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
                    : wsStatus === 'connecting' ? 'Connecting to agent server...'
                    : wsStatus === 'disconnected' ? 'Type a message to send when connected...'
                    : 'How can I help you today?'
                }
                rows={1}
                className="w-full bg-transparent text-sm text-foreground
                           placeholder:text-hint
                           outline-none resize-none leading-relaxed
                           disabled:opacity-40
                           px-5 pt-4 pb-3 md:pb-2 pr-6"
                style={{
                  height: '52px',
                  minHeight: '52px',
                  maxHeight: '120px',
                }}
              />

              {/* Bottom toolbar */}
              <div className="app-toolbar">
                <div>
                  <input ref={fileInputRef} type="file" accept={TEXT_ATTACHMENT_ACCEPT} className="sr-only" tabIndex={-1} aria-hidden="true" onChange={(event) => { void addTextFile(event.target.files?.[0]); event.target.value = '' }} />
                  <button type="button" onClick={() => fileInputRef.current?.click()} title="Attach text or code file" aria-label="Attach text or code file" className="app-message-action min-w-11 min-h-11 flex items-center justify-center"><Paperclip size={25} /></button>
                </div>
                <AnimatePresence mode="wait" initial={false}>
                  {(agentStatus === 'thinking' || agentStatus === 'streaming') && messages.length > 0 ? (
                    <motion.button
                      key="stop"
                      onClick={handleInterrupt}
                      initial={{ scale: 0.7, opacity: 0 }}
                      animate={{ scale: 1, opacity: 1 }}
                      exit={{ scale: 0.7, opacity: 0 }}
                      transition={{ duration: 0.12 }}
                      whileHover={{ scale: 1.03 }}
                      whileTap={{ scale: 0.97 }}
                      title="Stop"
                      aria-label="Stop agent response"
                      className="min-w-11 min-h-11 rounded-full flex items-center justify-center cursor-pointer transition-colors duration-200 bg-white/[0.08] border border-white/[0.14] hover:bg-red-500/20 hover:border-red-500/30"
                    >
                      <Square size={11} className="text-muted fill-current" />
                    </motion.button>
                  ) : (
                    <motion.button
                      key="send"
                      onClick={handleSend}
                      disabled={!canSend}
                      aria-label="Send message"
                      initial={{ scale: 0.7, opacity: 0 }}
                      animate={{ scale: 1, opacity: 1 }}
                      exit={{ scale: 0.7, opacity: 0 }}
                      transition={{ duration: 0.12 }}
                      whileHover={canSend ? { scale: 1.03 } : {}}
                      whileTap={canSend ? { scale: 0.97 } : {}}
                      className="app-send"
                    >
                      <ArrowUp size={26} strokeWidth={2.2} />
                    </motion.button>
                  )}
                </AnimatePresence>
              </div>
            </div>

            {attachmentNotice && <p role="status" className="mt-2 text-xs text-muted">{attachmentNotice}</p>}

            {showCenteredComposer && !input.trim() && (
              <div className="app-suggestions">
                {QUICK_ACTIONS.map(({ label, prompt, Icon }) => (
                  <button key={label} onClick={() => handleQuickAction(prompt)}>
                    <Icon size={22} />{label}
                  </button>
                ))}
                <button onClick={() => setShowMoreActions(value => !value)} aria-expanded={showMoreActions}>
                  <MoreHorizontal size={22} />
                  {showMoreActions ? 'Fewer suggestions' : 'More suggestions'}
                  <ChevronDown size={18} />
                </button>
                {showMoreActions && MORE_ACTIONS.map((action) => (
                  <button key={action.label} onClick={() => handleQuickAction(action.prompt)}
                    className="app-extra">
                    {action.label}
                  </button>
                ))}
              </div>
            )}
          </div>

        </div>

      </div>

    </div>
  )
}


















