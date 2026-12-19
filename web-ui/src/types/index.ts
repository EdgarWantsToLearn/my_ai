export type AgentStatus = 'idle' | 'thinking' | 'streaming' | 'needs_input'
export type WsStatus = 'connecting' | 'connected' | 'disconnected'

interface BaseMsg { id: string; ts: number }
export interface UserMsg extends BaseMsg { kind: 'user'; text: string }
export interface AiMsg extends BaseMsg { kind: 'ai'; text: string; streaming: boolean }
export interface ToolMsg extends BaseMsg {
  kind: 'tool'; name: string; success: boolean; detail?: string
}
export interface InputMsg extends BaseMsg { kind: 'input'; question: string }
export interface ErrorMsg extends BaseMsg { kind: 'error'; text: string; reason?: string }

export type Msg = UserMsg | AiMsg | ToolMsg | InputMsg | ErrorMsg

export type ToolIcon = React.FC<{ size?: number; style?: React.CSSProperties; className?: string }>

export interface ConversationRecord {
  id: string
  title: string   // first user message, max 50 chars
  ts: number      // Date.now() at save time
  messages: Msg[]
  pinned?: boolean
  archived?: boolean
}

export interface WsTelemetry {
  lastConnectMs: number | null
  reconnectAttempts: number
  successfulConnects: number
  lastConnectedAt: number | null
}

export interface MemoryFact {
  id: string
  content: string
  scope: 'project'
  source: string
  timestamp: string
}
