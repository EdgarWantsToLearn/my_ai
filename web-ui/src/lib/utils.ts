export const uid = () => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`
}

/**
 * Strip <thinking> and <plan> blocks for the main display area.
 * During streaming, also removes partial open tags so users never see raw XML mid-stream.
 */
export function getDisplayText(raw: string, isStreaming: boolean): string {
  let out = raw
  out = out.replace(/<thinking>[\s\S]*?<\/thinking>/g, '')
  out = out.replace(/<plan>[\s\S]*?<\/plan>/g, '')
  if (isStreaming) {
    out = out.replace(/<thinking>[\s\S]*$/, '')
    out = out.replace(/<plan>[\s\S]*$/, '')
  }
  return out.trim()
}

/** Extract the completed <plan>…</plan> block (null if absent or still streaming). */
export function extractPlan(raw: string): string | null {
  const m = raw.match(/<plan>([\s\S]*?)<\/plan>/)
  return m ? m[1].trim() : null
}
