import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import { resolveWsUrl, shouldReconnectWsClose } from '@/src/lib/constants'
import { uid } from '@/src/lib/utils'
import type { Msg, AgentStatus, WsStatus, WsTelemetry, MemoryFact } from '@/src/types'

const BASE_RECONNECT_MS = 200
const MAX_RECONNECT_MS = 8_000
const MAX_RECONNECT_ATTEMPTS = 12

function jitteredDelay(attempt: number): number {
  const exp = Math.min(MAX_RECONNECT_MS, BASE_RECONNECT_MS * (2 ** Math.max(0, attempt - 1)))
  const jitter = Math.floor(Math.random() * 250)
  return exp + jitter
}

export function useAgent() {
  const [messages, setMessages] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [memoryFacts, setMemoryFacts] = useState<MemoryFact[]>([])
  const [memoryError, setMemoryError] = useState('')
  const [wsStatus, setWsStatus] = useState<WsStatus>('connecting')
  const [agentStatus, setAgentStatus] = useState<AgentStatus>('idle')
  const [wsTelemetry, setWsTelemetry] = useState<WsTelemetry>({
    lastConnectMs: null,
    reconnectAttempts: 0,
    successfulConnects: 0,
    lastConnectedAt: null,
  })

  const wsRef = useRef<WebSocket | null>(null)
  const connectRef = useRef<(() => void) | null>(null)
  const streamIdRef = useRef<string | null>(null)
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const reconnectAttemptsRef = useRef(0)
  const manualCloseRef = useRef(false)
  const connectStartedAtRef = useRef<number>(0)

  const bottomRef = useRef<HTMLDivElement>(null)
  const messagesContainerRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const wsUrl = useMemo(() => resolveWsUrl(), [])
  useEffect(() => {
    if (typeof window !== 'undefined') {
      ;(window as unknown as { __wsTelemetry?: WsTelemetry }).__wsTelemetry = wsTelemetry
    }
  }, [wsTelemetry])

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
      setWsTelemetry((prev) => ({ ...prev, reconnectAttempts: reconnectAttemptsRef.current }))
      const delay = jitteredDelay(reconnectAttemptsRef.current)
      reconnectTimerRef.current = setTimeout(connect, delay)
    }

    function connect() {
      if (manualCloseRef.current) return

      connectStartedAtRef.current = performance.now()
      const ws = new WebSocket(wsUrl)
      wsRef.current = ws
      setWsStatus('connecting')
      setMemoryError('')

      ws.onopen = () => {
        const elapsedMs = Math.round(performance.now() - connectStartedAtRef.current)
        const retriesUsed = reconnectAttemptsRef.current
        reconnectAttemptsRef.current = 0
        setWsStatus('connected')
        setWsTelemetry((prev) => ({
          lastConnectMs: elapsedMs,
          reconnectAttempts: retriesUsed,
          successfulConnects: prev.successfulConnects + 1,
          lastConnectedAt: Date.now(),
        }))
        console.info('[ws] connected', { elapsedMs, retriesUsed, url: wsUrl })
      }

      ws.onclose = (event: CloseEvent) => {
        wsRef.current = null
        clearReconnectTimer()
        setAgentStatus('idle')
        setMemoryFacts([])
        setMemoryError('Memory unavailable while disconnected.')
        if (streamIdRef.current) {
          const sid = streamIdRef.current
          setMessages((p) => p.map((m) => m.id === sid && m.kind === 'ai' ? { ...m, streaming: false } : m))
          streamIdRef.current = null
        }

        if (manualCloseRef.current) {
          setWsStatus('disconnected')
          console.warn('[ws] disconnected (manual close)', { url: wsUrl })
          return
        }

        if (!shouldReconnectWsClose(event.code)) {
          setWsStatus('disconnected')
          console.error('[ws] disconnected (policy violation)', {
            code: event.code,
            reason: event.reason,
            url: wsUrl,
          })
          return
        }

        if (reconnectAttemptsRef.current >= MAX_RECONNECT_ATTEMPTS) {
          setWsStatus('disconnected')
          console.error('[ws] disconnected (max retries reached)', { retries: reconnectAttemptsRef.current, url: wsUrl })
          return
        }

        setWsStatus('connecting')
        scheduleReconnect(connect)
      }

      ws.onerror = () => {
        // Let onclose drive reconnect policy and UI status changes.
      }

      ws.onmessage = (event: MessageEvent) => {
        let frame: Record<string, unknown>
        try { frame = JSON.parse(event.data as string) as Record<string, unknown> }
        catch { return }

        switch (frame.type) {
          case 'memories':
            setMemoryFacts(Array.isArray(frame.data) ? frame.data as MemoryFact[] : [])
            setMemoryError('')
            break
          case 'memory_updated':
          case 'memory_forgotten':
            ws.send(JSON.stringify({ command: 'memories' }))
            break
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
            setMemoryError(String(frame.message ?? 'Memory request failed'))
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

    connectRef.current = connect
    connect()

    return () => {
      manualCloseRef.current = true
      connectRef.current = null
      clearReconnectTimer()
      const ws = wsRef.current
      wsRef.current = null
      ws?.close()
    }
  }, [wsUrl])

  const retryConnection = useCallback(() => {
    if (wsRef.current || !connectRef.current) return
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current)
    reconnectTimerRef.current = null
    reconnectAttemptsRef.current = 0
    connectRef.current()
  }, [])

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

  const editUserMessage = useCallback((id: string, text: string) => {
    const trimmed = text.trim()
    if (!trimmed) return
    setMessages((previous) => previous.map((message) => message.id === id && message.kind === 'user' ? { ...message, text: trimmed } : message))
  }, [])

  const askAgain = useCallback((text: string) => {
    const ws = wsRef.current
    if (!text.trim() || wsStatus !== 'connected' || !ws || ws.readyState !== WebSocket.OPEN || agentStatus !== 'idle') return
    ws.send(JSON.stringify({ message: text.trim() }))
    setMessages((previous) => [...previous, { id: uid(), ts: Date.now(), kind: 'user', text: text.trim() }])
    streamIdRef.current = null
    setAgentStatus('thinking')
  }, [wsStatus, agentStatus])

  const handleInterrupt = useCallback(() => {
    const ws = wsRef.current
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ command: 'interrupt' }))
    }
  }, [])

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

  const requestMemories = useCallback(() => {
    const ws = wsRef.current
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ command: 'memories' }))
    else setMemoryError('Memory unavailable while disconnected.')
  }, [])

  const editMemory = useCallback((id: string, content: string) => {
    const ws = wsRef.current
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ command: 'edit_memory', id, content }))
  }, [])

  const forgetMemory = useCallback((id: string) => {
    const ws = wsRef.current
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ command: 'forget_memory', id }))
  }, [])

  const canSend =
    wsStatus === 'connected' &&
    agentStatus !== 'thinking' &&
    agentStatus !== 'streaming' &&
    input.trim().length > 0

  return {
    messages,
    memoryFacts,
    memoryError,
    requestMemories,
    editMemory,
    forgetMemory,
    input,
    setInput,
    wsStatus,
    agentStatus,
    wsTelemetry,
    retryConnection,
    canSend,
    handleSend,
    editUserMessage,
    askAgain,
    handleInterrupt,
    handleReset,
    loadConversation,
    textareaRef,
    bottomRef,
    messagesContainerRef,
  }
}


