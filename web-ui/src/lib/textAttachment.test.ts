import { describe, expect, it } from 'vitest'
import { readTextAttachment } from './textAttachment'

describe('readTextAttachment', () => {
  it('inserts a text file into the message with a visible filename', async () => {
    const file = new File(['hello'], 'notes.md', { type: 'text/markdown' })
    expect(await readTextAttachment(file)).toBe('[File: notes.md]\nhello\n[/File]')
  })
  it('rejects unsupported and oversized files', async () => {
    await expect(readTextAttachment(new File(['x'], 'image.png'))).rejects.toThrow('text or code')
    await expect(readTextAttachment(new File(['x'.repeat(100_001)], 'large.txt'))).rejects.toThrow('too large')
  })
})
