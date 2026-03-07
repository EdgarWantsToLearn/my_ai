import { ClipboardList } from 'lucide-react'

export function PlanCard({ planText }: { planText: string }) {
  const lines = planText.split('\n')
  const title = lines.find((l) => l.startsWith('Task:'))?.replace('Task:', '').trim() ?? ''
  const steps = lines
    .filter((l) => /^\[[ x]\]/.test(l))
    .map((l) => ({ done: l[1] === 'x', text: l.replace(/^\[[ x]\]\s*/, '') }))
  const done = steps.filter((s) => s.done).length

  return (
    <div className="my-3 rounded-xl overflow-hidden text-sm border border-primary/[22] bg-indigo-900/[14]">
      <div className="flex items-center justify-between px-4 py-2 border-b border-primary/15 bg-primary/8">
        <div className="flex items-center gap-2">
          <ClipboardList size={13} className="text-indigo-400" />
          <span className="text-xs font-semibold text-indigo-300 uppercase tracking-wider">Plan</span>
        </div>
        {steps.length > 0 && (
          <span className="text-[11px] text-indigo-400/60 tabular-nums">{done} / {steps.length}</span>
        )}
      </div>

      {title && (
        <p className="px-4 py-2 text-xs text-slate-300 border-b border-primary/10">{title}</p>
      )}

      {steps.length > 0 && (
        <ul className="px-4 py-2.5 space-y-2">
          {steps.map((step, i) => (
            <li key={i} className="flex items-start gap-2.5">
              <span
                className={`mt-0.5 flex-shrink-0 w-4 h-4 rounded-full flex items-center justify-center text-[9px] font-bold ${
                  step.done
                    ? 'bg-primary/40 border border-primary/60 text-indigo-200'
                    : 'border border-muted'
                }`}
              >
                {step.done ? '✓' : ''}
              </span>
              <span className={`text-xs leading-relaxed ${step.done ? 'text-slate-500 line-through' : 'text-slate-300'}`}>
                {step.text}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
