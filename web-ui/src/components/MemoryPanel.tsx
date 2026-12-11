import { useState } from 'react'
import type { MemoryFact } from '@/src/types'

export function MemoryPanel({ facts, error, onRefresh, onEdit, onForget, onClose }: {
  facts: MemoryFact[]
  error: string
  onRefresh: () => void
  onEdit: (id: string, content: string) => void
  onForget: (id: string) => void
  onClose: () => void
}) {
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  return <section aria-label="Project memory" className="absolute right-3 top-14 z-30 w-[min(420px,calc(100vw-24px))] max-h-[70vh] overflow-auto rounded-xl border border-white/10 bg-surface p-4 shadow-xl">
    <div className="flex items-center justify-between gap-2 mb-3">
      <h2 className="font-medium text-foreground">Project memory</h2>
      <div className="flex gap-2 text-sm"><button onClick={onRefresh}>Refresh</button><button onClick={onClose}>Close</button></div>
    </div>
    {error && <p role="alert" className="text-red-400 text-sm">{error}</p>}
    {facts.length === 0 && <p className="text-muted text-sm">No shared project facts saved.</p>}
    {facts.map(fact => <article key={fact.id} className="border-t border-white/10 py-3 text-sm">
      {editing === fact.id ? <textarea aria-label="Edit memory" className="w-full rounded bg-elevated p-2 text-foreground" value={draft} onChange={event => setDraft(event.target.value)} /> : <p className="text-foreground whitespace-pre-wrap">{fact.content}</p>}
      <p className="text-hint text-xs mt-1">{fact.scope} · {fact.source} · {fact.timestamp || 'date unavailable'}</p>
      <div className="flex gap-3 mt-2">
        {editing === fact.id ? <button onClick={() => { if (draft.trim()) { onEdit(fact.id, draft.trim()); setEditing(null) } }}>Save</button> : <button onClick={() => { setEditing(fact.id); setDraft(fact.content) }}>Edit</button>}
        <button onClick={() => { if (window.confirm('Forget this project memory?')) onForget(fact.id) }} className="text-red-400">Forget</button>
      </div>
    </article>)}
  </section>
}
