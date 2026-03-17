import { beforeEach, describe, expect, it } from 'vitest'
import { resolveWsUrl } from '@/src/lib/constants'

describe('resolveWsUrl', () => {
  beforeEach(() => {
    delete process.env.NEXT_PUBLIC_WS_URL
  })

  it('uses the explicit env override when present', () => {
    process.env.NEXT_PUBLIC_WS_URL = 'ws://example.test/ws'
    window.history.pushState({}, '', 'http://localhost:3000/')

    expect(resolveWsUrl()).toBe('ws://example.test/ws')
  })

  it('targets the backend port in local dev when no override is set', () => {
    window.history.pushState({}, '', 'http://localhost:3000/')

    expect(resolveWsUrl()).toBe('ws://localhost:8001/ws')
  })
})
