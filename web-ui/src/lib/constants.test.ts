import { beforeEach, describe, expect, it } from 'vitest'
import { resolveWsUrl, shouldReconnectWsClose } from '@/src/lib/constants'

describe('resolveWsUrl', () => {
  beforeEach(() => {
    delete process.env.NEXT_PUBLIC_WS_URL
    delete process.env.NEXT_PUBLIC_WS_SHARED_TOKEN
  })

  it('uses the explicit env override when present', () => {
    process.env.NEXT_PUBLIC_WS_URL = 'ws://example.test/ws'
    window.history.pushState({}, '', 'http://localhost:3000/')

    expect(resolveWsUrl()).toBe('ws://example.test/ws')
  })

  it('appends the shared token when configured', () => {
    process.env.NEXT_PUBLIC_WS_URL = 'ws://example.test/ws'
    process.env.NEXT_PUBLIC_WS_SHARED_TOKEN = 'secret-token'
    window.history.pushState({}, '', 'http://localhost:3000/')

    expect(resolveWsUrl()).toBe('ws://example.test/ws?token=secret-token')
  })

  it('targets the backend port in local dev when no override is set', () => {
    window.history.pushState({}, '', 'http://localhost:3000/')

    expect(resolveWsUrl()).toBe('ws://localhost:8001/ws')
  })

  it('does not reconnect after policy-violation closes', () => {
    expect(shouldReconnectWsClose(1008)).toBe(false)
    expect(shouldReconnectWsClose(1006)).toBe(true)
  })
})
