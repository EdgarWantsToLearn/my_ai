import {
  FileText, FolderOpen, Code2, Search, MessageSquare, CheckCircle2, ClipboardList,
} from 'lucide-react'
import type { ToolIcon } from '@/src/types'

function appendWsToken(url: URL): string {
  const token = process.env.NEXT_PUBLIC_WS_SHARED_TOKEN?.trim()
  if (token) {
    url.searchParams.set('token', token)
  }
  return url.toString()
}

export function resolveWsUrl(): string {
  const fromEnv = process.env.NEXT_PUBLIC_WS_URL?.trim()
  if (fromEnv) {
    return appendWsToken(new URL(fromEnv))   // explicit override (e.g. direct backend access)
  }

  if (typeof window !== 'undefined') {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const isLocalDev =
      window.location.hostname === 'localhost' ||
      window.location.hostname === '127.0.0.1'

    // In local dev the Next.js app runs on :3000 while the backend defaults
    // to :8001. Point directly at the backend so the browser does not depend
    // on websocket proxy/rewrite behavior.
    const wsUrl = new URL(`${protocol}//${window.location.host}/ws`)
    if (isLocalDev && window.location.port === '3000') {
      wsUrl.port = '8001'
    }
    return appendWsToken(wsUrl)
  }
  return appendWsToken(new URL('ws://127.0.0.1:8001/ws'))
}

export function shouldReconnectWsClose(code: number): boolean {
  return code !== 1008
}

export const TOOL_META: Record<string, { label: string; Icon: ToolIcon; accent: string }> = {
  read_file:              { label: 'Reading file',    Icon: FileText as ToolIcon,     accent: '#3b82f6' },
  write_file:             { label: 'Writing file',    Icon: FileText as ToolIcon,     accent: '#f59e0b' },
  run_code:               { label: 'Running code',    Icon: Code2 as ToolIcon,        accent: '#8b5cf6' },
  lint_code:              { label: 'Linting code',    Icon: Code2 as ToolIcon,        accent: '#f97316' },
  list_files:             { label: 'Listing files',   Icon: FolderOpen as ToolIcon,   accent: '#3b82f6' },
  scan_project_structure: { label: 'Scanning project',Icon: FolderOpen as ToolIcon,   accent: '#06b6d4' },
  search_web:             { label: 'Searching web',   Icon: Search as ToolIcon,       accent: '#10b981' },
  update_plan:            { label: 'Updating plan',   Icon: ClipboardList as ToolIcon,accent: '#6366f1' },
  finish_task:            { label: 'Task complete',   Icon: CheckCircle2 as ToolIcon, accent: '#10b981' },
  request_input:          { label: 'Requesting input',Icon: MessageSquare as ToolIcon,accent: '#f59e0b' },
}

export const SPRING = { type: 'spring' as const, stiffness: 380, damping: 30 }

export const STARTER_PROMPTS = [
  'Scan the project structure',
  'Write a hello world script',
  'Explain how agent memory works',
  'Search the web for Python asyncio tips',
]


