import { memo } from 'react'
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter'
import { vscDarkPlus } from 'react-syntax-highlighter/dist/esm/styles/prism'
import ReactMarkdown from 'react-markdown'

export const CodeBlock = memo(function CodeBlock({
  className,
  children,
}: {
  className?: string
  children?: React.ReactNode
}) {
  const lang = /language-(\w+)/.exec(className ?? '')?.[1]

  if (lang) {
    return (
      <SyntaxHighlighter
        language={lang}
        style={vscDarkPlus}
        PreTag="div"
        customStyle={{
          margin: '0.75rem 0',
          borderRadius: '0.625rem',
          fontSize: '0.775rem',
          lineHeight: '1.65',
          border: '1px solid var(--code-border)',
          background: 'var(--code-bg)',
        }}
        codeTagProps={{ style: { fontFamily: 'var(--font-geist-mono), ui-monospace, monospace' } }}
      >
        {String(children).replace(/\n$/, '')}
      </SyntaxHighlighter>
    )
  }

  return (
    <code className="px-1.5 py-0.5 rounded-md text-[0.8em] font-mono bg-primary/16 text-indigo-300">
      {children}
    </code>
  )
})

// ── Shared Markdown component map ───────────────────────────────────────────

type MdProps = { children?: React.ReactNode }
type AProps = MdProps & { href?: string }
type CodeProps = MdProps & { className?: string }

export const MD: Parameters<typeof ReactMarkdown>[0]['components'] = {
  code: ({ className, children }: CodeProps) => <CodeBlock className={className}>{children}</CodeBlock>,
  pre: ({ children }: MdProps) => <div className="overflow-x-auto">{children}</div>,
  a: ({ href, children }: AProps) => (
    <a href={href} target="_blank" rel="noreferrer"
      className="text-indigo-400 hover:text-indigo-300 underline underline-offset-2 transition-colors break-all">
      {children}
    </a>
  ),
  p: ({ children }: MdProps) => <p className="my-1.5 text-sm leading-relaxed text-slate-200 break-words [overflow-wrap:anywhere]">{children}</p>,
  ul: ({ children }: MdProps) => <ul className="list-disc list-inside my-2 space-y-1 text-sm text-slate-300 break-words [overflow-wrap:anywhere]">{children}</ul>,
  ol: ({ children }: MdProps) => <ol className="list-decimal list-inside my-2 space-y-1 text-sm text-slate-300 break-words [overflow-wrap:anywhere]">{children}</ol>,
  h1: ({ children }: MdProps) => <h1 className="text-xl font-bold text-slate-100 mt-4 mb-2">{children}</h1>,
  h2: ({ children }: MdProps) => <h2 className="text-lg font-semibold text-slate-100 mt-3 mb-1.5">{children}</h2>,
  h3: ({ children }: MdProps) => <h3 className="text-base font-semibold text-slate-200 mt-2 mb-1">{children}</h3>,
  hr: () => <hr className="my-3 border-white/10" />,
  blockquote: ({ children }: MdProps) => (
    <blockquote className="border-l-2 border-primary/40 pl-3 my-2 text-slate-400 italic text-sm break-words [overflow-wrap:anywhere]">{children}</blockquote>
  ),
  table: ({ children }: MdProps) => (
    <div className="overflow-x-auto my-3">
      <table className="text-sm border-collapse w-full">{children}</table>
    </div>
  ),
  th: ({ children }: MdProps) => (
    <th className="px-3 py-1.5 text-left text-xs font-semibold text-slate-300 uppercase tracking-wide border border-white/8 bg-white/4">
      {children}
    </th>
  ),
  td: ({ children }: MdProps) => (
    <td className="px-3 py-1.5 text-slate-400 text-xs border border-white/6">
      {children}
    </td>
  ),
}


