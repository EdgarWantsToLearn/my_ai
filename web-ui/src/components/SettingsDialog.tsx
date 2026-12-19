'use client'

import { useEffect, useRef } from 'react'
import { X } from 'lucide-react'

export function SettingsDialog({ onClose }: { onClose: () => void }) {
  const dialogRef = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="settings-title"
      onCancel={onClose}
      onClick={(event) => {
        if (event.target === dialogRef.current) onClose()
      }}
      className="app-settings-dialog"
    >
      <div className="flex items-start justify-between gap-6">
        <div>
          <h2 id="settings-title" className="text-xl font-semibold text-foreground">Settings</h2>
          <p className="mt-2 text-sm text-muted">Your preferences will appear here as they become available.</p>
        </div>
        <button onClick={onClose} aria-label="Close settings" className="app-settings-close min-w-11 min-h-11 flex items-center justify-center rounded-xl">
          <X size={18} />
        </button>
      </div>
    </dialog>
  )
}
