import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { useConversations } from './useConversations'
import type { Msg } from '@/src/types'

const messages: Msg[] = [{ id: 'm1', ts: 1, kind: 'user', text: 'Original prompt' }]

describe('useConversations organization', () => {
  beforeEach(() => localStorage.clear())

  it('loads saved conversations from localStorage on init', () => {
    localStorage.setItem('my_ai_conversations', JSON.stringify([
      { id: 'c1', title: 'Saved', ts: 1, messages },
    ]))
    const { result } = renderHook(() => useConversations())
    expect(result.current.conversations).toHaveLength(1)
    expect(result.current.conversations[0].title).toBe('Saved')
  })

  it('saves, deletes and restores a conversation', () => {
    const { result } = renderHook(() => useConversations())
    let id: string | null = null
    act(() => { id = result.current.saveConversation(messages) })
    expect(result.current.conversations).toHaveLength(1)
    act(() => result.current.deleteConversation(id!))
    expect(result.current.conversations).toHaveLength(0)
    expect(result.current.deletedConversation?.id).toBe(id)
    act(() => result.current.undoDelete())
    expect(result.current.conversations[0].id).toBe(id)
    expect(JSON.parse(localStorage.getItem('my_ai_conversations') ?? '[]')).toHaveLength(1)
  })

  it('keeps a custom title, pin and archive state after autosave', () => {
    const { result } = renderHook(() => useConversations())
    let id: string | null = null
    act(() => { id = result.current.saveConversation(messages) })
    expect(id).toBeTruthy()
    act(() => result.current.updateConversation(id!, { title: 'My title', pinned: true, archived: true }))
    act(() => result.current.saveConversation(messages, id))
    expect(result.current.conversations[0]).toMatchObject({ title: 'My title', pinned: true, archived: true })
    expect(JSON.parse(localStorage.getItem('my_ai_conversations') ?? '[]')[0].title).toBe('My title')
  })
})
