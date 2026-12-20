import { useState } from 'react'
import { motion } from 'framer-motion'
import { SPRING } from '@/src/lib/constants'
import type { UserMsg } from '@/src/types'

export function UserMessage({ msg, onEdit, onUseInNewChat }: { msg: UserMsg; onEdit?: (text: string) => void; onUseInNewChat?: () => void }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(msg.text)
  return (
    <motion.div
      initial={{ opacity: 0, y: 14, x: 10 }}
      animate={{ opacity: 1, y: 0, x: 0 }}
      transition={SPRING}
      className="flex justify-end"
    >
      <div className="max-w-[92%] md:max-w-[80%] rounded-2xl rounded-tr-sm px-4 py-3 text-base text-foreground whitespace-pre-wrap leading-7 break-words [overflow-wrap:anywhere] bg-elevated border border-white/[0.08]">
        {editing ? <><textarea aria-label="Edit message" value={draft} onChange={(event) => setDraft(event.target.value)} className="w-full min-w-0 rounded-lg bg-transparent text-foreground outline-none" /><p className="mt-1 text-xs text-muted">This changes saved text only. Use Ask again for a new answer.</p></> : msg.text}
        <div className="mt-2 flex flex-wrap justify-end gap-2 text-xs text-muted">
          {editing ? <>
            <button type="button" className="app-message-action" onClick={() => { setEditing(false); setDraft(msg.text) }}>Cancel</button>
            <button type="button" className="app-message-action" onClick={() => { if (draft.trim()) { onEdit?.(draft); setEditing(false) } }}>Save edit</button>
          </> : <>
            <button type="button" className="app-message-action" onClick={() => void navigator.clipboard.writeText(msg.text)}>Copy</button>
            {onEdit && <button type="button" className="app-message-action" onClick={() => { setDraft(msg.text); setEditing(true) }}>Edit text</button>}
            {onUseInNewChat && <button type="button" className="app-message-action" onClick={onUseInNewChat}>Use in new chat</button>}
          </>}
        </div>
      </div>
    </motion.div>
  )
}

