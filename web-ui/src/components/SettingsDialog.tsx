'use client'

import { useEffect, useRef } from 'react'
import { X } from 'lucide-react'

export function SettingsDialog({ onClose, theme, onThemeChange, compact, onCompactChange }: {
  onClose: () => void
  theme: 'light' | 'dark'
  onThemeChange: (theme: 'light' | 'dark') => void
  compact: boolean
  onCompactChange: (compact: boolean) => void
}) {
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
          <p className="mt-2 text-sm text-muted">Customize the appearance of your workspace.</p>
        </div>
        <button onClick={onClose} aria-label="Close settings" className="app-settings-close min-w-11 min-h-11 flex items-center justify-center rounded-xl">
          <X size={18} />
        </button>
      </div>
      <div className="mt-6 border-t border-border pt-5">
        <p className="mb-3 text-sm font-medium text-foreground">Appearance</p>
        <div className="grid grid-cols-2 gap-2">
          <button type="button" aria-pressed={theme === 'light'} onClick={() => onThemeChange('light')} className="app-settings-choice min-h-11 rounded-xl px-3 text-sm">Light</button>
          <button type="button" aria-pressed={theme === 'dark'} onClick={() => onThemeChange('dark')} className="app-settings-choice min-h-11 rounded-xl px-3 text-sm">Dark</button>
        </div>
      </div>
      <label className="mt-5 flex min-h-11 items-center justify-between gap-4 text-sm text-foreground">
        Compact spacing
        <input type="checkbox" checked={compact} onChange={(event) => onCompactChange(event.target.checked)} className="h-5 w-5 accent-primary" />
      </label>
    </dialog>
  )
}
