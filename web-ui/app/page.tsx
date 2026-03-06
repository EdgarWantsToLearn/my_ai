'use client'

import { useState, useEffect, useRef, useCallback, memo } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter'
import { vscDarkPlus } from 'react-syntax-highlighter/dist/esm/styles/prism'
import {
  Bot, User, Send, RefreshCw, Loader2, CheckCircle2, AlertCircle,
  FileText, FolderOpen, Code2, Search, MessageSquare, Zap, ClipboardList,
} from 'lucide-react'

// ── Types ──────────────────────────────────────────────────────────────────────

type AgentStatus = 'idle' | 'thinking' | 'streaming' | 'needs_input'
type WsStatus = 'connecting' | 'connected' | 'disconnected'

interface BaseMsg { id: string; ts: number }
interface UserMsg extends BaseMsg { kind: 'user'; text: string }
interface AiMsg extends BaseMsg { kind: 'ai'; text: string; streaming: boolean }
interface ToolMsg extends BaseMsg {
  kind: 'tool'; name: string; success: boolean; detail?: string
}
interface InputMsg extends BaseMsg { kind: 'input'; question: string }
interface ErrorMsg extends BaseMsg { kind: 'error'; text: string; reason?: string }

type Msg = UserMsg | AiMsg | ToolMsg | InputMsg | ErrorMsg

// ── Constants ──────────────────────────────────────────────────────────────────

const WS_URL = 'ws://192.168.0.107:8000/ws'

type ToolIcon = React.FC<{ size?: number; style?: React.CSSProperties; className?: string }>

const TOOL_META: Record<string, { label: string; Icon: ToolIcon; accent: string }> = {
  read_file: { label: 'Reading file', Icon: FileText as ToolIcon, accent: '#3b82f6' },
  write_file: { label: 'Writing file', Icon: FileText as ToolIcon, accent: '#f59e0b' },
  run_code: { label: 'Running code', Icon: Code2 as ToolIcon, accent: '#8b5cf6' },
  lint_code: { label: 'Linting code', Icon: Code2 as ToolIcon, accent: '#f97316' },
  list_files: { label: 'Listing files', Icon: FolderOpen as ToolIcon, accent: '#3b82f6' },
  scan_project_structure: { label: 'Scanning project', Icon: FolderOpen as ToolIcon, accent: '#06b6d4' },
  search_web: { label: 'Searching web', Icon: Search as ToolIcon, accent: '#10b981' },
  update_plan: { label: 'Updating plan', Icon: ClipboardList as ToolIcon, accent: '#6366f1' },
  finish_task: { label: 'Task complete', Icon: CheckCircle2 as ToolIcon, accent: '#10b981' },
  request_input: { label: 'Requesting input', Icon: MessageSquare as ToolIcon, accent: '#f59e0b' },
}

const SPRING = { type: 'spring' as const, stiffness: 380, damping: 30 }

const STARTER_PROMPTS = [
  'Scan the project structure',
  'Write a hello world script',
  'Explain how agent memory works',
  'Search the web for Python asyncio tips',
]

// ── Utilities ──────────────────────────────────────────────────────────────────

let _counter = 0
const uid = () => String(++_counter)

/**
 * Strip <thinking> and <plan> blocks for the main display area.
 * During streaming, also removes any partial open tags so users never
 * see raw XML mid-stream.
 */
function getDisplayText(raw: string, isStreaming: boolean): string {
  let out = raw
  out = out.replace(/<thinking>[\s\S]*?<\/thinking>/g, '')
  out = out.replace(/<plan>[\s\S]*?<\/plan>/g, '')
  if (isStreaming) {
    out = out.replace(/<thinking>[\s\S]*$/, '')
    out = out.replace(/<plan>[\s\S]*$/, '')
  }
  return out.trim()
}

/** Extract the completed <plan>…</plan> block (null if absent/still streaming). */
function extractPlan(raw: string): string | null {
  const m = raw.match(/<plan>([\s\S]*?)<\/plan>/)
  return m ? m[1].trim() : null
}

// ── TypingDots ─────────────────────────────────────────────────────────────────

function TypingDots() {
  return (
    <span className="inline-flex items-center gap-1 ml-1.5">
      {[0, 1, 2].map((i) => (
        <motion.span
          key={i}
          className="inline-block w-1.5 h-1.5 rounded-full bg-indigo-400"
          animate={{ opacity: [0.2, 1, 0.2] }}
          transition={{ duration: 1.4, repeat: Infinity, delay: i * 0.22 }}
        />
      ))}
    </span>
  )
}

// ── PlanCard ───────────────────────────────────────────────────────────────────

function PlanCard({ planText }: { planText: string }) {
  const lines = planText.split('\n')
  const title = lines.find((l) => l.startsWith('Task:'))?.replace('Task:', '').trim() ?? ''
  const steps = lines
    .filter((l) => /^\[[ x]\]/.test(l))
    .map((l) => ({ done: l[1] === 'x', text: l.replace(/^\[[ x]\]\s*/, '') }))
  const done = steps.filter((s) => s.done).length

  return (
    <div
      className="my-3 rounded-xl overflow-hidden text-sm"
      style={{ border: '1px solid rgba(99,102,241,0.22)', background: 'rgba(49,46,129,0.14)' }}
    >
      <div
        className="flex items-center justify-between px-4 py-2"
        style={{ borderBottom: '1px solid rgba(99,102,241,0.15)', background: 'rgba(99,102,241,0.08)' }}
      >
        <div className="flex items-center gap-2">
          <ClipboardList size={13} className="text-indigo-400" />
          <span className="text-xs font-semibold text-indigo-300 uppercase tracking-wider">Plan</span>
        </div>
        {steps.length > 0 && (
          <span className="text-[11px] text-indigo-400/60 tabular-nums">{done} / {steps.length}</span>
        )}
      </div>

      {title && (
        <p className="px-4 py-2 text-xs text-slate-300" style={{ borderBottom: '1px solid rgba(99,102,241,0.1)' }}>
          {title}
        </p>
      )}

      {steps.length > 0 && (
        <ul className="px-4 py-2.5 space-y-2">
          {steps.map((step, i) => (
            <li key={i} className="flex items-start gap-2.5">
              <span
                className="mt-0.5 flex-shrink-0 w-4 h-4 rounded-full flex items-center justify-center text-[9px] font-bold"
                style={
                  step.done
                    ? { background: 'rgba(99,102,241,0.4)', border: '1px solid rgba(99,102,241,0.6)', color: '#c7d2fe' }
                    : { border: '1px solid #475569' }
                }
              >
                {step.done ? '✓' : ''}
              </span>
              <span className={`text-xs leading-relaxed ${step.done ? 'text-slate-500 line-through' : 'text-slate-300'}`}>
                {step.text}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

// ── CodeBlock ──────────────────────────────────────────────────────────────────

const CodeBlock = memo(function CodeBlock({
  className,
  children,
}: {
  className?: string
  children?: React.ReactNode
}) {
  const lang = /language-(\w+)/.exec(className ?? '')?.[1]

  if (lang) {
    return (
      <SyntaxHighlighter
        language={lang}
        style={vscDarkPlus}
        PreTag="div"
        customStyle={{
          margin: '0.75rem 0',
          borderRadius: '0.625rem',
          fontSize: '0.775rem',
          lineHeight: '1.65',
          border: '1px solid rgba(255,255,255,0.07)',
          background: '#0c0c14',
        }}
        codeTagProps={{ style: { fontFamily: 'var(--font-geist-mono), ui-monospace, monospace' } }}
      >
        {String(children).replace(/\n$/, '')}
      </SyntaxHighlighter>
    )
  }

  return (
    <code
      className="px-1.5 py-0.5 rounded-md text-[0.8em] font-mono"
      style={{ background: 'rgba(99,102,241,0.16)', color: '#a5b4fc' }}
    >
      {children}
    </code>
  )
})

// ── Shared Markdown components ─────────────────────────────────────────────────

type MdProps = { children?: React.ReactNode }
type AProps = MdProps & { href?: string }
type CodeProps = MdProps & { className?: string }

const MD: Parameters<typeof ReactMarkdown>[0]['components'] = {
  code: ({ className, children }: CodeProps) => <CodeBlock className={className}>{children}</CodeBlock>,
  pre: ({ children }: MdProps) => <div className="overflow-x-auto">{children}</div>,
  a: ({ href, children }: AProps) => (
    <a href={href} target="_blank" rel="noreferrer"
      className="text-indigo-400 hover:text-indigo-300 underline underline-offset-2 transition-colors">
      {children}
    </a>
  ),
  p: ({ children }: MdProps) => <p className="my-1.5 text-sm leading-relaxed text-slate-200">{children}</p>,
  ul: ({ children }: MdProps) => <ul className="list-disc list-inside my-2 space-y-1 text-sm text-slate-300">{children}</ul>,
  ol: ({ children }: MdProps) => <ol className="list-decimal list-inside my-2 space-y-1 text-sm text-slate-300">{children}</ol>,
  h1: ({ children }: MdProps) => <h1 className="text-xl font-bold text-slate-100 mt-4 mb-2">{children}</h1>,
  h2: ({ children }: MdProps) => <h2 className="text-lg font-semibold text-slate-100 mt-3 mb-1.5">{children}</h2>,
  h3: ({ children }: MdProps) => <h3 className="text-base font-semibold text-slate-200 mt-2 mb-1">{children}</h3>,
  hr: () => <hr className="my-3 border-white/10" />,
  blockquote: ({ children }: MdProps) => (
    <blockquote className="border-l-2 border-indigo-500/40 pl-3 my-2 text-slate-400 italic text-sm">{children}</blockquote>
  ),
  table: ({ children }: MdProps) => (
    <div className="overflow-x-auto my-3">
      <table className="text-sm border-collapse w-full">{children}</table>
    </div>
  ),
  th: ({ children }: MdProps) => (
    <th className="px-3 py-1.5 text-left text-xs font-semibold text-slate-300 uppercase tracking-wide"
      style={{ border: '1px solid rgba(255,255,255,0.08)', background: 'rgba(255,255,255,0.04)' }}>
      {children}
    </th>
  ),
  td: ({ children }: MdProps) => (
    <td className="px-3 py-1.5 text-slate-400 text-xs"
      style={{ border: '1px solid rgba(255,255,255,0.06)' }}>
      {children}
    </td>
  ),
}

// ── AiMessage ──────────────────────────────────────────────────────────────────

function AiMessage({ msg }: { msg: AiMsg }) {
  const plan = msg.streaming ? null : extractPlan(msg.text)
  const displayText = getDisplayText(msg.text, msg.streaming)
  const isEmpty = !displayText && !plan

  if (isEmpty && !msg.streaming) return null

  return (
    <motion.div
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={SPRING}
      className="flex gap-3 max-w-[88%]"
    >
      {/* Avatar */}
      <div
        className="flex-shrink-0 w-8 h-8 rounded-full flex items-center justify-center"
        style={{ background: 'linear-gradient(135deg,#4f46e5,#7c3aed)', boxShadow: '0 0 16px rgba(99,102,241,0.3)' }}
      >
        <Bot size={14} className="text-white" />
      </div>

      {/* Bubble */}
      <div
        className="flex-1 rounded-2xl rounded-tl-sm px-4 py-3"
        style={{
          background: 'rgba(255,255,255,0.04)',
          backdropFilter: 'blur(16px)',
          border: '1px solid rgba(255,255,255,0.08)',
          boxShadow: '0 4px 28px rgba(0,0,0,0.35)',
        }}
      >
        {plan && <PlanCard planText={plan} />}

        {displayText
          ? <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD}>{displayText}</ReactMarkdown>
          : msg.streaming
            ? <span className="text-slate-500 italic text-sm">Thinking</span>
            : null
        }

        {msg.streaming && <TypingDots />}
      </div>
    </motion.div>
  )
}

// ── UserMessage ────────────────────────────────────────────────────────────────

function UserMessage({ msg }: { msg: UserMsg }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 14, x: 10 }}
      animate={{ opacity: 1, y: 0, x: 0 }}
      transition={SPRING}
      className="flex gap-3 flex-row-reverse max-w-[80%] ml-auto"
    >
      <div
        className="flex-shrink-0 w-8 h-8 rounded-full flex items-center justify-center"
        style={{ background: 'rgba(255,255,255,0.08)', border: '1px solid rgba(255,255,255,0.12)' }}
      >
        <User size={14} className="text-slate-300" />
      </div>

      <div
        className="rounded-2xl rounded-tr-sm px-4 py-3 text-sm text-white whitespace-pre-wrap leading-relaxed"
        style={{
          background: 'linear-gradient(135deg,#4338ca,#6d28d9)',
          boxShadow: '0 4px 24px rgba(99,102,241,0.22)',
        }}
      >
        {msg.text}
      </div>
    </motion.div>
  )
}

// ── ToolCard ───────────────────────────────────────────────────────────────────

function ToolCard({ msg }: { msg: ToolMsg }) {
  const { label, Icon, accent } = TOOL_META[msg.name] ?? { label: msg.name, Icon: Zap as ToolIcon, accent: '#64748b' }
  const preview = msg.detail
    ? msg.detail.length > 90 ? msg.detail.slice(0, 90) + '…' : msg.detail
    : undefined

  return (
    <motion.div
      initial={{ opacity: 0, x: -18 }}
      animate={{ opacity: 1, x: 0 }}
      transition={SPRING}
      className="flex items-center gap-3 ml-11 py-2 px-3 rounded-xl text-xs"
      style={{
        background: msg.success
          ? `linear-gradient(135deg,${accent}14,rgba(0,0,0,0.25))`
          : 'linear-gradient(135deg,rgba(239,68,68,0.1),rgba(0,0,0,0.25))',
        border: `1px solid ${msg.success ? accent : '#ef4444'}28`,
        backdropFilter: 'blur(8px)',
        maxWidth: '72%',
      }}
    >
      {/* Icon */}
      <div
        className="flex-shrink-0 w-6 h-6 rounded-lg flex items-center justify-center"
        style={{ background: `${msg.success ? accent : '#ef4444'}22` }}
      >
        {msg.success
          ? <Icon size={12} style={{ color: accent }} />
          : <AlertCircle size={12} className="text-red-400" />
        }
      </div>

      {/* Label + preview */}
      <div className="flex-1 min-w-0 flex items-baseline gap-2">
        <span className="font-semibold flex-shrink-0" style={{ color: msg.success ? accent : '#f87171' }}>
          {label}
        </span>
        {preview && <span className="text-slate-500 truncate">{preview}</span>}
      </div>

      {/* Badge */}
      <span
        className="flex-shrink-0 px-1.5 py-0.5 rounded-md text-[10px] font-bold uppercase tracking-widest"
        style={{
          background: msg.success ? `${accent}1a` : 'rgba(239,68,68,0.12)',
          color: msg.success ? accent : '#f87171',
        }}
      >
        {msg.success ? 'ok' : 'err'}
      </span>
    </motion.div>
  )
}

// ── InputPromptCard ────────────────────────────────────────────────────────────

function InputPromptCard({ msg }: { msg: InputMsg }) {
  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.97, y: 8 }}
      animate={{ opacity: 1, scale: 1, y: 0 }}
      transition={SPRING}
      className="ml-11 rounded-xl overflow-hidden"
      style={{
        border: '1px solid rgba(245,158,11,0.28)',
        background: 'linear-gradient(135deg,rgba(245,158,11,0.07),rgba(0,0,0,0.2))',
        backdropFilter: 'blur(12px)',
        maxWidth: '76%',
      }}
    >
      <div
        className="flex items-center gap-2 px-4 py-2"
        style={{ borderBottom: '1px solid rgba(245,158,11,0.15)', background: 'rgba(245,158,11,0.06)' }}
      >
        <MessageSquare size={12} className="text-amber-400" />
        <span className="text-xs font-semibold text-amber-400 uppercase tracking-wider">
          Agent needs clarification
        </span>
      </div>
      <p className="px-4 py-3 text-sm text-slate-300 leading-relaxed">{msg.question}</p>
    </motion.div>
  )
}

// ── ErrorCard ──────────────────────────────────────────────────────────────────

function ErrorCard({ msg }: { msg: ErrorMsg }) {
  const isBreaker = msg.reason === 'circuit_breaker'
  return (
    <motion.div
      initial={{ opacity: 0, x: -16 }}
      animate={{ opacity: 1, x: 0 }}
      transition={SPRING}
      className="ml-11 rounded-xl px-4 py-3 text-sm"
      style={{
        background: 'linear-gradient(135deg,rgba(239,68,68,0.08),rgba(0,0,0,0.25))',
        border: '1px solid rgba(239,68,68,0.2)',
        maxWidth: '76%',
      }}
    >
      <div className="flex items-center gap-2 mb-1.5">
        <AlertCircle size={13} className="text-red-400 flex-shrink-0" />
        <span className="text-xs font-bold text-red-400 uppercase tracking-wide">
          {isBreaker ? 'Circuit breaker tripped' : 'Error'}
        </span>
      </div>
      <p className="text-xs text-slate-400 leading-relaxed">{msg.text}</p>
      {isBreaker && (
        <p className="text-xs text-slate-600 mt-1.5">History cleared — you can start a new task.</p>
      )}
    </motion.div>
  )
}

// ── StatusPill ─────────────────────────────────────────────────────────────────

function StatusPill({ wsStatus, agentStatus }: { wsStatus: WsStatus; agentStatus: AgentStatus }) {
  if (wsStatus === 'connecting') {
    return (
      <div className="flex items-center gap-1.5 px-3 py-1 rounded-full text-xs text-slate-500"
        style={{ background: 'rgba(255,255,255,0.04)', border: '1px solid rgba(255,255,255,0.08)' }}>
        <Loader2 size={10} className="animate-spin" />
        Connecting…
      </div>
    )
  }
  if (wsStatus === 'disconnected') {
    return (
      <div className="flex items-center gap-1.5 px-3 py-1 rounded-full text-xs text-red-400"
        style={{ background: 'rgba(239,68,68,0.08)', border: '1px solid rgba(239,68,68,0.2)' }}>
        <span className="w-1.5 h-1.5 rounded-full bg-red-500" />
        Disconnected
      </div>
    )
  }

  const active = agentStatus !== 'idle'
  const labels: Record<AgentStatus, string> = {
    idle: 'Ready', thinking: 'Thinking…', streaming: 'Responding…', needs_input: 'Awaiting input',
  }

  return (
    <div
      className="flex items-center gap-1.5 px-3 py-1 rounded-full text-xs transition-all duration-500"
      style={
        active
          ? { background: 'rgba(99,102,241,0.12)', border: '1px solid rgba(99,102,241,0.3)', color: '#a5b4fc' }
          : { background: 'rgba(16,185,129,0.08)', border: '1px solid rgba(16,185,129,0.2)', color: '#6ee7b7' }
      }
    >
      <motion.span
        className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${active ? 'bg-indigo-400' : 'bg-emerald-500'}`}
        animate={active ? { opacity: [1, 0.3, 1] } : { opacity: 1 }}
        transition={{ duration: 1.3, repeat: Infinity }}
      />
      {labels[agentStatus]}
    </div>
  )
}

// ── ThinkingRow ────────────────────────────────────────────────────────────────

function ThinkingRow() {
  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -4 }}
      transition={SPRING}
      className="flex gap-3 items-center max-w-[60%]"
    >
      <div
        className="flex-shrink-0 w-8 h-8 rounded-full flex items-center justify-center"
        style={{ background: 'linear-gradient(135deg,#4f46e5,#7c3aed)' }}
      >
        <Bot size={14} className="text-white" />
      </div>
      <div
        className="px-4 py-3 rounded-2xl rounded-tl-sm text-sm"
        style={{ background: 'rgba(255,255,255,0.04)', border: '1px solid rgba(255,255,255,0.08)' }}
      >
        <span className="text-slate-500 italic">Thinking</span>
        <TypingDots />
      </div>
    </motion.div>
  )
}

// ── ChatPage ───────────────────────────────────────────────────────────────────

export default function ChatPage() {
  const [messages, setMessages] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [wsStatus, setWsStatus] = useState<WsStatus>('connecting')
  const [agentStatus, setAgentStatus] = useState<AgentStatus>('idle')

  const wsRef = useRef<WebSocket | null>(null)
  const streamIdRef = useRef<string | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  // ── Auto-scroll ────────────────────────────────────────────────────────────
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // ── WebSocket lifecycle ────────────────────────────────────────────────────
  useEffect(() => {
    let ws: WebSocket
    let reconnectTimer: ReturnType<typeof setTimeout>

    function connect() {
      ws = new WebSocket(WS_URL)
      wsRef.current = ws
      setWsStatus('connecting')

      ws.onopen = () => setWsStatus('connected')
      ws.onclose = () => {
        setWsStatus('disconnected')
        reconnectTimer = setTimeout(connect, 3000)
      }

      ws.onmessage = (event: MessageEvent) => {
        let frame: Record<string, unknown>
        try { frame = JSON.parse(event.data as string) as Record<string, unknown> }
        catch { return }

        switch (frame.type) {

          case 'text': {
            setAgentStatus('streaming')
            const chunk = String(frame.content ?? '')
            if (!streamIdRef.current) {
              const id = uid()
              streamIdRef.current = id
              setMessages((p) => [...p, { id, ts: Date.now(), kind: 'ai', text: chunk, streaming: true }])
            } else {
              const sid = streamIdRef.current
              setMessages((p) =>
                p.map((m) => m.id === sid && m.kind === 'ai' ? { ...m, text: m.text + chunk } : m)
              )
            }
            break
          }

          case 'tool': {
            const raw = frame.output ?? frame.content ?? frame.error ?? frame.answer ?? frame.tree
            setMessages((p) => [...p, {
              id: uid(), ts: Date.now(), kind: 'tool',
              name: String(frame.name ?? 'unknown'),
              success: (frame.success as boolean) !== false,
              detail: raw != null ? String(raw) : undefined,
            }])
            break
          }

          case 'needs_input': {
            if (streamIdRef.current) {
              const sid = streamIdRef.current
              setMessages((p) => p.map((m) => m.id === sid ? { ...m, streaming: false } : m))
              streamIdRef.current = null
            }
            setAgentStatus('needs_input')
            setMessages((p) => [...p, {
              id: uid(), ts: Date.now(), kind: 'input',
              question: String(frame.question ?? ''),
            }])
            break
          }

          case 'done': {
            if (streamIdRef.current) {
              const sid = streamIdRef.current
              setMessages((p) => p.map((m) => m.id === sid ? { ...m, streaming: false } : m))
              streamIdRef.current = null
            }
            // finish_task sends an unstreamed summary → add a new bubble
            const resp = String(frame.response ?? '').trim()
            if (resp) {
              setMessages((p) => [...p, { id: uid(), ts: Date.now(), kind: 'ai', text: resp, streaming: false }])
            }
            setAgentStatus('idle')
            break
          }

          case 'error': {
            if (streamIdRef.current) {
              const sid = streamIdRef.current
              setMessages((p) => p.map((m) => m.id === sid ? { ...m, streaming: false } : m))
              streamIdRef.current = null
            }
            setMessages((p) => [...p, {
              id: uid(), ts: Date.now(), kind: 'error',
              text: String(frame.message ?? 'Unknown error'),
              reason: frame.reason != null ? String(frame.reason) : undefined,
            }])
            setAgentStatus('idle')
            break
          }
        }
      }
    }

    connect()
    return () => { clearTimeout(reconnectTimer); ws?.close() }
  }, [])

  // ── Send ───────────────────────────────────────────────────────────────────
  const handleSend = useCallback(() => {
    const text = input.trim()
    if (
      !text ||
      wsStatus !== 'connected' ||
      agentStatus === 'thinking' ||
      agentStatus === 'streaming'
    ) return

    wsRef.current?.send(JSON.stringify({ message: text }))
    setMessages((p) => [...p, { id: uid(), ts: Date.now(), kind: 'user', text }])
    setInput('')
    streamIdRef.current = null
    setAgentStatus('thinking')
    if (textareaRef.current) textareaRef.current.style.height = '44px'
  }, [input, wsStatus, agentStatus])

  // ── Reset ──────────────────────────────────────────────────────────────────
  const handleReset = useCallback(() => {
    wsRef.current?.send(JSON.stringify({ command: 'reset' }))
    setMessages([])
    streamIdRef.current = null
    setAgentStatus('idle')
  }, [])

  const canSend =
    wsStatus === 'connected' &&
    agentStatus !== 'thinking' &&
    agentStatus !== 'streaming' &&
    input.trim().length > 0

  // ── Render ─────────────────────────────────────────────────────────────────
  return (
    <div className="flex flex-col h-screen" style={{ background: '#08080f' }}>

      {/* Ambient gradient overlay */}
      <div
        aria-hidden
        className="fixed inset-0 pointer-events-none select-none"
        style={{
          background: [
            'radial-gradient(ellipse 65% 45% at 15% 5%,  rgba(99,102,241,0.06) 0%, transparent 65%)',
            'radial-gradient(ellipse 55% 40% at 85% 90%, rgba(139,92,246,0.04) 0%, transparent 65%)',
          ].join(', '),
        }}
      />

      {/* ── Header ─────────────────────────────────────────────────────────── */}
      <header
        className="flex-shrink-0 flex items-center justify-between px-5 py-3.5 z-20"
        style={{
          borderBottom: '1px solid rgba(255,255,255,0.06)',
          background: 'rgba(8,8,15,0.88)',
          backdropFilter: 'blur(24px)',
        }}
      >
        <div className="flex items-center gap-3">
          <div
            className="w-9 h-9 rounded-xl flex items-center justify-center flex-shrink-0"
            style={{ background: 'linear-gradient(135deg,#4f46e5,#7c3aed)', boxShadow: '0 0 24px rgba(99,102,241,0.35)' }}
          >
            <Bot size={17} className="text-white" />
          </div>
          <div>
            <h1 className="text-sm font-semibold text-slate-100 leading-none tracking-tight">AI Agent</h1>
            <p className="text-[11px] text-slate-500 mt-0.5 leading-none">DevBot · Autonomous</p>
          </div>
        </div>

        <div className="flex items-center gap-2.5">
          <StatusPill wsStatus={wsStatus} agentStatus={agentStatus} />
          <button
            onClick={handleReset}
            title="Reset agent history"
            className="w-8 h-8 rounded-lg flex items-center justify-center text-slate-600 hover:text-slate-300 transition-colors duration-200"
            style={{ background: 'rgba(255,255,255,0.04)', border: '1px solid rgba(255,255,255,0.07)' }}
          >
            <RefreshCw size={13} />
          </button>
        </div>
      </header>

      {/* ── Message list ────────────────────────────────────────────────────── */}
      <div className="flex-1 overflow-y-auto px-4 py-6 z-10 relative">

        {/* Empty state */}
        {messages.length === 0 && (
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.1, ...SPRING }}
            className="flex flex-col items-center justify-center min-h-full text-center gap-5 pb-8"
          >
            <div
              className="w-16 h-16 rounded-2xl flex items-center justify-center"
              style={{ background: 'linear-gradient(135deg,#4f46e5,#7c3aed)', boxShadow: '0 0 52px rgba(99,102,241,0.28)' }}
            >
              <Bot size={28} className="text-white" />
            </div>

            <div>
              <h2 className="text-base font-semibold text-slate-200 mb-1.5">Ready to assist</h2>
              <p className="text-sm text-slate-500 max-w-xs leading-relaxed">
                Describe a task, paste code, or ask anything. The agent can read files,
                run code in Docker, and search the web autonomously.
              </p>
            </div>

            <div className="flex flex-wrap gap-2 justify-center">
              {STARTER_PROMPTS.map((s) => (
                <button
                  key={s}
                  onClick={() => setInput(s)}
                  className="px-3.5 py-1.5 rounded-full text-xs text-slate-400 hover:text-slate-200 transition-all duration-200"
                  style={{ border: '1px solid rgba(255,255,255,0.08)', background: 'rgba(255,255,255,0.03)' }}
                >
                  {s}
                </button>
              ))}
            </div>
          </motion.div>
        )}

        {/* Message rows */}
        <div className="flex flex-col gap-4">
          <AnimatePresence initial={false}>
            {messages.map((msg) => (
              <div key={msg.id}>
                {msg.kind === 'user' && <UserMessage msg={msg} />}
                {msg.kind === 'ai' && <AiMessage msg={msg} />}
                {msg.kind === 'tool' && <ToolCard msg={msg} />}
                {msg.kind === 'input' && <InputPromptCard msg={msg} />}
                {msg.kind === 'error' && <ErrorCard msg={msg} />}
              </div>
            ))}
          </AnimatePresence>

          {/* Standalone thinking row (no AI message created yet) */}
          <AnimatePresence>
            {agentStatus === 'thinking' && <ThinkingRow key="thinking" />}
          </AnimatePresence>
        </div>

        <div ref={bottomRef} />
      </div>

      {/* ── Input bar ───────────────────────────────────────────────────────── */}
      <div
        className="flex-shrink-0 px-4 pb-4 pt-3 z-20"
        style={{
          borderTop: '1px solid rgba(255,255,255,0.06)',
          background: 'rgba(8,8,15,0.92)',
          backdropFilter: 'blur(24px)',
        }}
      >
        {/* Needs-input context banner */}
        <AnimatePresence>
          {agentStatus === 'needs_input' && (
            <motion.div
              key="banner"
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: 4 }}
              transition={{ duration: 0.18 }}
              className="flex items-center gap-2 mb-2 px-3 py-1.5 rounded-lg text-xs text-amber-400"
              style={{ background: 'rgba(245,158,11,0.07)', border: '1px solid rgba(245,158,11,0.2)' }}
            >
              <MessageSquare size={11} />
              <span>Replying to agent&apos;s question — type your answer below</span>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Textarea + send */}
        <div
          className="flex items-end gap-3 p-3 rounded-2xl"
          style={{
            background: 'rgba(255,255,255,0.04)',
            border: '1px solid rgba(255,255,255,0.09)',
            backdropFilter: 'blur(12px)',
          }}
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
              agentStatus === 'needs_input' ? 'Type your reply to the agent…'
                : wsStatus !== 'connected' ? 'Connecting to agent server…'
                  : 'Describe a task or ask a question…'
            }
            disabled={wsStatus !== 'connected'}
            rows={1}
            className="flex-1 bg-transparent text-sm text-slate-200 placeholder-slate-600 outline-none resize-none leading-relaxed disabled:opacity-40"
            style={{ height: '44px', minHeight: '44px', maxHeight: '120px', paddingTop: '10px', paddingBottom: '10px' }}
          />

          <motion.button
            onClick={handleSend}
            disabled={!canSend}
            whileHover={canSend ? { scale: 1.07 } : {}}
            whileTap={canSend ? { scale: 0.93 } : {}}
            className="flex-shrink-0 w-9 h-9 rounded-xl flex items-center justify-center"
            style={{
              background: canSend ? 'linear-gradient(135deg,#4f46e5,#7c3aed)' : 'rgba(255,255,255,0.05)',
              boxShadow: canSend ? '0 4px 18px rgba(99,102,241,0.32)' : 'none',
              cursor: canSend ? 'pointer' : 'not-allowed',
              transition: 'all 0.2s',
            }}
          >
            <Send size={14} className={canSend ? 'text-white' : 'text-slate-600'} />
          </motion.button>
        </div>

        <p className="text-center text-[10px] text-slate-700 mt-2 select-none">
          Enter to send · Shift+Enter for newline
        </p>
      </div>
    </div>
  )
}
