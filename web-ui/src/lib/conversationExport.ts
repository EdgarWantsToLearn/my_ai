import type { ConversationRecord, Msg } from '@/src/types'

function messageText(message: Msg): string {
  if ('text' in message) return message.text
  if (message.kind === 'input') return message.question
  return message.detail ?? ''
}

export function conversationMarkdown(conversation: ConversationRecord): string {
  const sections = conversation.messages.map((message) => {
    const role = message.kind === 'ai' ? 'Assistant' : message.kind === 'user' ? 'You' : message.kind === 'tool' ? `Tool: ${message.name}` : message.kind === 'input' ? 'Question' : 'Error'
    return `## ${role}\n\n${messageText(message).trim()}`
  })
  return `# ${conversation.title}\n\n${sections.join('\n\n')}`.trim() + '\n'
}

export function downloadConversation(conversation: ConversationRecord, format: 'md' | 'json') {
  const text = format === 'md' ? conversationMarkdown(conversation) : JSON.stringify(conversation, null, 2)
  const blob = new Blob([text], { type: format === 'md' ? 'text/markdown;charset=utf-8' : 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${conversation.title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 60) || 'conversation'}.${format}`
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export async function shareConversation(conversation: ConversationRecord) {
  const text = conversationMarkdown(conversation)
  if (navigator.share) {
    await navigator.share({ title: conversation.title, text })
    return 'Shared'
  }
  await navigator.clipboard.writeText(text)
  return 'Conversation copied to clipboard'
}
