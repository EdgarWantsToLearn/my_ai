import type { ConversationRecord } from '@/src/types'

const normalize = (value: string) => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase()

export function filterConversations(conversations: ConversationRecord[], query: string): ConversationRecord[] {
  const needle = normalize(query.trim())
  if (!needle) return conversations
  return conversations.filter((conversation) =>
    normalize(conversation.title).includes(needle) ||
    conversation.messages.some((message) => {
      const body = 'text' in message ? message.text : 'question' in message ? message.question : 'detail' in message ? message.detail ?? '' : ''
      return normalize(body).includes(needle)
    })
  )
}
