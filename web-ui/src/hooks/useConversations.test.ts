import { renderHook, act } from '@testing-library/react'
import { useConversations } from '@/src/hooks/useConversations'
import type { Msg } from '@/src/types'

const userMessage: Msg = {
  id: 'u1',
  ts: Date.now(),
  kind: 'user',
  text: 'My first prompt',
}

const aiMessage: Msg = {
  id: 'a1',
  ts: Date.now(),
  kind: 'ai',
  text: 'Answer',
  streaming: false,
}

describe('useConversations', () => {
  it('loads saved conversations from localStorage on init', () => {
    localStorage.setItem('my_ai_conversations', JSON.stringify([
      { id: 'c1', title: 'Saved', ts: 1, messages: [userMessage] },
    ]))

    const { result } = renderHook(() => useConversations())
    expect(result.current.conversations).toHaveLength(1)
    expect(result.current.conversations[0].title).toBe('Saved')
  })

  it('saves and deletes a conversation', () => {
    const { result } = renderHook(() => useConversations())

    let id: string | null = null
    act(() => {
      id = result.current.saveConversation([userMessage, aiMessage], null)
    })

    expect(id).toBeTruthy()
    expect(result.current.conversations).toHaveLength(1)

    act(() => {
      result.current.deleteConversation(id as string)
    })

    expect(result.current.conversations).toHaveLength(0)
    expect(result.current.deletedConversation?.id).toBe(id)

    act(() => {
      result.current.undoDelete()
    })

    expect(result.current.conversations).toHaveLength(1)
    expect(result.current.conversations[0].id).toBe(id)
    expect(JSON.parse(localStorage.getItem('my_ai_conversations') ?? '[]')).toHaveLength(1)
  })
})
