import {
  FileText, FolderOpen, Code2, Search, MessageSquare, CheckCircle2, ClipboardList,
} from 'lucide-react'
import type { ToolIcon } from '@/src/types'

export function resolveWsUrl(): string {
  const fromEnv = process.env.NEXT_PUBLIC_WS_URL?.trim()
  if (fromEnv) {
    if (typeof window !== 'undefined') {
      try {
        const parsed = new URL(fromEnv)
        const envHost = parsed.hostname.toLowerCase()
        const isLoopback = envHost === '127.0.0.1' || envHost === 'localhost'
        const pageHost = window.location.hostname.toLowerCase()
        const pageIsRemote = pageHost !== '127.0.0.1' && pageHost !== 'localhost'
        if (isLoopback && pageIsRemote) {
          parsed.hostname = window.location.hostname
          return parsed.toString()
        }
        // Env is a LAN IP but page is loopback (desktop browser at localhost)
        const pageIsLoopback = !pageIsRemote
        if (!isLoopback && pageIsLoopback) {
          parsed.hostname = window.location.hostname
          return parsed.toString()
        }
      } catch {
        // Keep raw env value if it's not a valid absolute URL.
      }
    }
    return fromEnv
  }

  if (typeof window !== 'undefined') {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const { hostname, host, port } = window.location

    // Common local-dev setup: Next on :3000 and backend WS on :8000.
    if (port === '3000') return `${protocol}//${hostname}:8000/ws`

    return `${protocol}//${host}/ws`
  }

  return 'ws://127.0.0.1:8000/ws'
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


