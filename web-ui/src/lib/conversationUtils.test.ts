import { describe, expect, it } from 'vitest'
import { filterConversations } from './conversationUtils'
import type { ConversationRecord } from '@/src/types'

const chats: ConversationRecord[] = [
  { id: '1', title: 'Projet été', ts: 1, messages: [{ id: 'm1', ts: 1, kind: 'user', text: 'Bonjour' }] },
  { id: '2', title: 'Analyse', ts: 2, messages: [{ id: 'm2', ts: 2, kind: 'ai', text: 'Le résultat est 42', streaming: false }] },
]

describe('filterConversations', () => {
  it('finds titles without accent sensitivity and searches message bodies', () => {
    expect(filterConversations(chats, 'ete').map((chat) => chat.id)).toEqual(['1'])
    expect(filterConversations(chats, 'résultat').map((chat) => chat.id)).toEqual(['2'])
    expect(filterConversations(chats, 'missing')).toEqual([])
  })
})
