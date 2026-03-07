import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import { resolveWsUrl } from '@/src/lib/constants'
import { uid } from '@/src/lib/utils'
import type { Msg, AgentStatus, WsStatus } from '@/src/types'

const BASE_RECONNECT_MS = 180
const MAX_RECONNECT_MS = 1_500
const MAX_RECONNECT_ATTEMPTS = 20
const FAST_RETRY_COUNT = 5
const FAST_RETRY_MS = 120

function jitteredDelay(attempt: number): number {
  const exp = Math.min(MAX_RECONNECT_MS, BASE_RECONNECT_MS * (2 ** Math.max(0, attempt - 1)))
  const jitter = Math.floor(Math.random() * 60)
  return exp + jitter
}

function connectTimeoutForAttempt(attempt: number): number {
  if (attempt <= 3) return 1_200
  return 2_000
}

function buildWsCandidates(primaryUrl: string): string[] {
  const candidates = new Set<string>([primaryUrl])

  if (typeof window !== 'undefined') {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const { hostname, host } = window.location
    candidates.add(`${protocol}//${hostname}:8000/ws`)
    candidates.add(`${protocol}//${host}/ws`)
  }

  return [...candidates]
}

export function useAgent() {
  const [messages, setMessages] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [wsStatus, setWsStatus] = useState<WsStatus>('connecting')
  const [agentStatus, setAgentStatus] = useState<AgentStatus>('idle')

  const wsRef = useRef<WebSocket | null>(null)
  const streamIdRef = useRef<string | null>(null)
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const reconnectAttemptsRef = useRef(0)
  const manualCloseRef = useRef(false)

  const bottomRef = useRef<HTMLDivElement>(null)
  const messagesContainerRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const wsUrl = useMemo(() => resolveWsUrl(), [])
  const wsCandidates = useMemo(() => buildWsCandidates(wsUrl), [wsUrl])

  useEffect(() => {
    manualCloseRef.current = false

    function clearReconnectTimer() {
      if (reconnectTimerRef.current) {
        clearTimeout(reconnectTimerRef.current)
        reconnectTimerRef.current = null
      }
    }

    function scheduleReconnect(connect: () => void) {
      if (manualCloseRef.current) return

      if (reconnectAttemptsRef.current >= MAX_RECONNECT_ATTEMPTS) {
        setWsStatus('disconnected')
        return
      }

      reconnectAttemptsRef.current += 1
      const attempt = reconnectAttemptsRef.current
      const delay = attempt <= FAST_RETRY_COUNT
        ? FAST_RETRY_MS
        : jitteredDelay(attempt - FAST_RETRY_COUNT)

      reconnectTimerRef.current = setTimeout(connect, delay)
    }

    function connect() {
      if (manualCloseRef.current) return

      const attempt = reconnectAttemptsRef.current
      const candidateIndex = attempt % wsCandidates.length
      const targetUrl = wsCandidates[candidateIndex] ?? wsCandidates[0] ?? wsUrl

      const ws = new WebSocket(targetUrl)
      wsRef.current = ws
      setWsStatus('connecting')

      const openTimeout = setTimeout(() => {
        if (ws.readyState === WebSocket.CONNECTING) {
          try { ws.close() } catch {}
        }
      }, connectTimeoutForAttempt(attempt + 1))

      ws.onopen = () => {
        clearTimeout(openTimeout)
        reconnectAttemptsRef.current = 0
        setWsStatus('connected')
      }

      ws.onclose = () => {
        clearTimeout(openTimeout)
        wsRef.current = null
        clearReconnectTimer()

        if (manualCloseRef.current) {
          setWsStatus('disconnected')
          return
        }

        if (reconnectAttemptsRef.current >= MAX_RECONNECT_ATTEMPTS) {
          setWsStatus('disconnected')
          return
        }

        setWsStatus('connecting')
        scheduleReconnect(connect)
      }

      ws.onerror = () => {
        clearTimeout(openTimeout)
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

    return () => {
      manualCloseRef.current = true
      clearReconnectTimer()
      const ws = wsRef.current
      wsRef.current = null
      ws?.close()
    }
  }, [wsCandidates, wsUrl])

  const handleSend = useCallback(() => {
    const text = input.trim()
    const ws = wsRef.current
    if (
      !text ||
      wsStatus !== 'connected' ||
      !ws ||
      ws.readyState !== WebSocket.OPEN ||
      agentStatus === 'thinking' ||
      agentStatus === 'streaming'
    ) return

    ws.send(JSON.stringify({ message: text }))
    setMessages((p) => [...p, { id: uid(), ts: Date.now(), kind: 'user', text }])
    setInput('')
    streamIdRef.current = null
    setAgentStatus('thinking')
    if (textareaRef.current) textareaRef.current.style.height = '44px'
  }, [input, wsStatus, agentStatus])

  const handleReset = useCallback(() => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ command: 'reset' }))
    }
    setMessages([])
    streamIdRef.current = null
    setAgentStatus('idle')
  }, [])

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
    messagesContainerRef,
  }
}
