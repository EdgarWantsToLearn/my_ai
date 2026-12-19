import { describe, expect, it } from 'vitest'
import { conversationMarkdown } from './conversationExport'

describe('conversationMarkdown', () => {
  it('exports user and assistant messages in readable order', () => {
    const output = conversationMarkdown({ id: '1', title: 'Test chat', ts: 1, messages: [
      { id: 'u', ts: 1, kind: 'user', text: 'Question' },
      { id: 'a', ts: 2, kind: 'ai', text: 'Answer', streaming: false },
    ] })
    expect(output).toBe('# Test chat\n\n## You\n\nQuestion\n\n## Assistant\n\nAnswer\n')
  })
})
