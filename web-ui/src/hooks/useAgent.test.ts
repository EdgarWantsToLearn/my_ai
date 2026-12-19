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

  disconnect(code = 1008) {
    this.readyState = MockWebSocket.CLOSED
    this.onclose?.(new CloseEvent('close', { code }))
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

  it('edits local message text and asks the agent again as a new turn', () => {
    const { result } = renderHook(() => useAgent())
    const ws = MockWebSocket.instances[0]
    act(() => ws.open())
    act(() => result.current.setInput('first question'))
    act(() => result.current.handleSend())
    const original = result.current.messages.find((message) => message.kind === 'user')
    expect(original).toBeTruthy()
    act(() => ws.emitMessage({ type: 'done', response: 'first answer' }))
    act(() => result.current.editUserMessage(original!.id, 'edited question'))
    expect(result.current.messages.find((message) => message.id === original!.id)).toMatchObject({ text: 'edited question' })
    act(() => result.current.askAgain('edited question'))
    expect(ws.sent.map((frame) => JSON.parse(frame))).toContainEqual({ message: 'edited question' })
    expect(result.current.messages.filter((message) => message.kind === 'user')).toHaveLength(2)
  })

  it('completes a simulated chat from prompt through response and new chat', () => {
    const { result } = renderHook(() => useAgent())
    const ws = MockWebSocket.instances[0]

    act(() => ws.open())
    act(() => result.current.setInput('Explain this project'))
    act(() => result.current.handleSend())

    expect(JSON.parse(ws.sent[0])).toMatchObject({ message: 'Explain this project' })
    expect(result.current.input).toBe('')
    expect(result.current.messages.find(message => message.kind === 'user')).toMatchObject({ text: 'Explain this project' })

    act(() => ws.emitMessage({ type: 'text', content: 'This is a coding agent.' }))
    expect(result.current.agentStatus).toBe('streaming')
    expect(result.current.messages.find(message => message.kind === 'ai')).toMatchObject({ text: 'This is a coding agent.', streaming: true })

    act(() => ws.emitMessage({ type: 'done', response: '' }))
    expect(result.current.agentStatus).toBe('idle')
    expect(result.current.messages.find(message => message.kind === 'ai')).toMatchObject({ text: 'This is a coding agent.', streaming: false })

    act(() => result.current.handleReset())
    expect(result.current.messages).toHaveLength(0)
    expect(ws.sent.map(frame => JSON.parse(frame))).toContainEqual({ command: 'reset' })
  })

  it('lists, edits, and forgets a project memory', () => {
    const { result } = renderHook(() => useAgent())
    const ws = MockWebSocket.instances[0]
    act(() => {
      ws.open()
      result.current.requestMemories()
      ws.emitMessage({ type: 'memories', data: [{ id: 'm1', content: 'port is 8127', scope: 'project', source: 'user_memory', timestamp: '2026-12-12' }] })
    })
    expect(result.current.memoryFacts[0].content).toBe('port is 8127')
    act(() => {
      result.current.editMemory('m1', 'port is 8128')
      result.current.forgetMemory('m1')
      ws.emitMessage({ type: 'memory_forgotten', removed: true })
    })
    expect(ws.sent.map(text => JSON.parse(text))).toContainEqual({ command: 'edit_memory', id: 'm1', content: 'port is 8128' })
    expect(ws.sent.map(text => JSON.parse(text))).toContainEqual({ command: 'forget_memory', id: 'm1' })
    expect(ws.sent.map(text => JSON.parse(text))).toContainEqual({ command: 'memories' })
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

  it('keeps the draft, stops thinking, and retries after a disconnect', () => {
    const { result } = renderHook(() => useAgent())
    const ws = MockWebSocket.instances[0]
    act(() => ws.open())
    act(() => result.current.setInput('unsent draft'))
    act(() => result.current.handleSend())
    act(() => result.current.setInput('another draft'))
    act(() => ws.disconnect())

    expect(result.current.wsStatus).toBe('disconnected')
    expect(result.current.agentStatus).toBe('idle')
    expect(result.current.input).toBe('another draft')
    expect(result.current.canSend).toBe(false)
    expect(result.current.memoryError).toContain('unavailable')

    act(() => result.current.retryConnection())
    expect(MockWebSocket.instances).toHaveLength(2)
    act(() => MockWebSocket.instances[1].open())
    expect(result.current.wsStatus).toBe('connected')
    expect(result.current.input).toBe('another draft')
  })

  it('marks a partial response as stopped when the connection drops', () => {
    const { result } = renderHook(() => useAgent())
    const ws = MockWebSocket.instances[0]
    act(() => {
      ws.open()
      ws.emitMessage({ type: 'text', content: 'Partial answer' })
    })
    expect(result.current.agentStatus).toBe('streaming')
    act(() => ws.disconnect())
    expect(result.current.agentStatus).toBe('idle')
    expect(result.current.messages.find(message => message.kind === 'ai')).toMatchObject({
      text: 'Partial answer',
      streaming: false,
    })
  })
})
