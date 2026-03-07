import { useState, useEffect, useCallback } from 'react'
import type { Msg, ConversationRecord } from '@/src/types'

const newId = () => crypto.randomUUID()

const STORAGE_KEY = 'my_ai_conversations'

function load(): ConversationRecord[] {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '[]') as ConversationRecord[]
  } catch {
    return []
  }
}

function persist(convs: ConversationRecord[]) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(convs))
}

export function useConversations() {
  const [conversations, setConversations] = useState<ConversationRecord[]>([])

  // Load from localStorage only on the client (avoids SSR mismatch)
  useEffect(() => {
    setConversations(load())
  }, [])

  const saveConversation = useCallback((messages: Msg[], existingId?: string | null) => {
    const firstUser = messages.find((m) => m.kind === 'user')
    if (!firstUser) return null

    const title = (firstUser as { text: string }).text.slice(0, 50)
    const id = existingId ?? newId()

    setConversations((prev) => {
      const exists = prev.some((c) => c.id === id)
      const updated: ConversationRecord = { id, title, ts: Date.now(), messages }
      const next = exists
        ? prev.map((c) => (c.id === id ? updated : c))
        : [updated, ...prev]
      persist(next)
      return next
    })

    return id
  }, [])

  const deleteConversation = useCallback((id: string) => {
    setConversations((prev) => {
      const next = prev.filter((c) => c.id !== id)
      persist(next)
      return next
    })
  }, [])

  return { conversations, saveConversation, deleteConversation }
}
