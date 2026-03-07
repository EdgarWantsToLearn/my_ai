import { renderHook, act } from '@testing-library/react'
import { useAgent } from '@/src/hooks/useAgent'

class MockWebSocket {
  static instances: MockWebSocket[] = []
  static CONNECTING = 0
  static OPEN = 1
  static CLOSING = 2
  static CLOSED = 3

  url: string
  readyState = MockWebSocket.CONNECTING
  sent: string[] = []

  onopen: ((event: Event) => void) | null = null
  onclose: ((event: CloseEvent) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null

  constructor(url: string) {
    this.url = url
    MockWebSocket.instances.push(this)
  }

  send(data: string) {
    this.sent.push(data)
  }

  close() {
    this.readyState = MockWebSocket.CLOSED
    this.onclose?.(new CloseEvent('close'))
  }

  open() {
    this.readyState = MockWebSocket.OPEN
    this.onopen?.(new Event('open'))
  }

  emitMessage(frame: Record<string, unknown>) {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(frame) }))
  }
}

describe('useAgent', () => {
  beforeEach(() => {
    MockWebSocket.instances = []
    ;(globalThis as unknown as { WebSocket: typeof WebSocket }).WebSocket = MockWebSocket as unknown as typeof WebSocket
    process.env.NEXT_PUBLIC_WS_URL = 'ws://test.local/ws'
  })

  it('connects and sends a user message', () => {
    const { result } = renderHook(() => useAgent())
    const ws = MockWebSocket.instances[0]
    expect(ws.url).toBe('ws://test.local/ws')

    act(() => {
      ws.open()
    })

    act(() => {
      result.current.setInput('hello')
    })

    act(() => {
      result.current.handleSend()
    })

    expect(ws.sent[0]).toContain('"message":"hello"')
    expect(result.current.messages.some((m) => m.kind === 'user')).toBe(true)
  })

  it('handles streaming then done', () => {
    const { result } = renderHook(() => useAgent())
    const ws = MockWebSocket.instances[0]

    act(() => {
      ws.open()
      ws.emitMessage({ type: 'text', content: 'Hi' })
      ws.emitMessage({ type: 'done', response: '' })
    })

    const ai = result.current.messages.find((m) => m.kind === 'ai')
    expect(ai).toBeTruthy()
    expect(result.current.agentStatus).toBe('idle')
  })

  it('sends reset command', () => {
    const { result } = renderHook(() => useAgent())
    const ws = MockWebSocket.instances[0]

    act(() => {
      ws.open()
      result.current.handleReset()
    })

    expect(ws.sent.some((p) => p.includes('"command":"reset"'))).toBe(true)
  })
})
