import { useState, useEffect, useRef, useCallback } from 'react'
import { WS_URL } from '@/src/lib/constants'
import { uid } from '@/src/lib/utils'
import type { Msg, AgentStatus, WsStatus } from '@/src/types'

export function useAgent() {
  const [messages, setMessages] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [wsStatus, setWsStatus] = useState<WsStatus>('connecting')
  const [agentStatus, setAgentStatus] = useState<AgentStatus>('idle')

  const wsRef = useRef<WebSocket | null>(null)
  const streamIdRef = useRef<string | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  // ── Auto-scroll ─────────────────────────────────────────────────────────────
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // ── WebSocket lifecycle ──────────────────────────────────────────────────────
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

  // ── Send ────────────────────────────────────────────────────────────────────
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

  // ── Reset ───────────────────────────────────────────────────────────────────
  const handleReset = useCallback(() => {
    wsRef.current?.send(JSON.stringify({ command: 'reset' }))
    setMessages([])
    streamIdRef.current = null
    setAgentStatus('idle')
  }, [])

  // ── Load conversation ────────────────────────────────────────────────────────
  const loadConversation = useCallback((msgs: Msg[]) => {
    setMessages(msgs)
    setAgentStatus('idle')
    streamIdRef.current = null
  }, [])

  const canSend =
    wsStatus === 'connected' &&
    agentStatus !== 'thinking' &&
    agentStatus !== 'streaming' &&
    input.trim().length > 0

  return {
    messages,
    input,
    setInput,
    wsStatus,
    agentStatus,
    canSend,
    handleSend,
    handleReset,
    loadConversation,
    textareaRef,
    bottomRef,
  }
}
