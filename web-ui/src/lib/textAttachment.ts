export const MAX_TEXT_ATTACHMENT_BYTES = 100_000
export const TEXT_ATTACHMENT_ACCEPT = '.txt,.md,.csv,.json,.yaml,.yml,.js,.jsx,.ts,.tsx,.py,.html,.css'

export async function readTextAttachment(file: File): Promise<string> {
  if (file.size > MAX_TEXT_ATTACHMENT_BYTES) throw new Error('File is too large (100 KB maximum).')
  if (!/\.(txt|md|csv|json|ya?ml|jsx?|tsx?|py|html|css)$/i.test(file.name)) throw new Error('Choose a text or code file.')
  const content = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(new Error('Could not read the file.'))
    reader.readAsText(file)
  })
  if (content.includes('\0')) throw new Error('This file does not appear to be text.')
  return `[File: ${file.name}]\n${content}\n[/File]`
}
