import { useState, useCallback } from 'react'
import type { Msg, ConversationRecord } from '@/src/types'
import { uid } from '@/src/lib/utils'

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
  const [deletedConversation, setDeletedConversation] = useState<ConversationRecord | null>(null)
  const [conversations, setConversations] = useState<ConversationRecord[]>(() => {
    if (typeof window === 'undefined') return []
    return load()
  })

  const saveConversation = useCallback((messages: Msg[], existingId?: string | null) => {
    const firstUser = messages.find((m) => m.kind === 'user')
    if (!firstUser) return null

    const title = (firstUser as { text: string }).text.slice(0, 50)
    const id = existingId ?? uid()

    setConversations((prev) => {
      const exists = prev.some((c) => c.id === id)
      const current = prev.find((c) => c.id === id)
      const updated: ConversationRecord = { id, title: current?.title ?? title, ts: Date.now(), messages, pinned: current?.pinned, archived: current?.archived }
      const next = exists
        ? prev.map((c) => (c.id === id ? updated : c))
        : [updated, ...prev]
      persist(next)
      return next
    })

    return id
  }, [])

  const deleteConversation = useCallback((id: string) => {
    setDeletedConversation(conversations.find((c) => c.id === id) ?? null)
    setConversations((prev) => {
      const next = prev.filter((c) => c.id !== id)
      persist(next)
      return next
    })
  }, [conversations])

  const undoDelete = useCallback(() => {
    if (!deletedConversation) return
    setConversations((prev) => {
      const next = [deletedConversation, ...prev.filter((c) => c.id !== deletedConversation.id)]
      persist(next)
      return next
    })
    setDeletedConversation(null)
  }, [deletedConversation])

  const updateConversation = useCallback((id: string, patch: Partial<Pick<ConversationRecord, 'title' | 'pinned' | 'archived'>>) => {
    setConversations((prev) => {
      const next = prev.map((conversation) => conversation.id === id ? { ...conversation, ...patch } : conversation)
      persist(next)
      return next
    })
  }, [])

  return { conversations, saveConversation, deleteConversation, deletedConversation, undoDelete, updateConversation }
}
