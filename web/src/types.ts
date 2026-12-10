export type Lang = 'en' | 'zh'

export interface TokenUsage {
  prompt_tokens: number
  completion_tokens: number
  cached_tokens: number
  total_tokens: number
}

export interface AppInfo {
  active_provider: string
  model: string
  enable_thinking: boolean
  auto_compact_enabled: boolean
  auto_compact_threshold: number
  message_count: number
  default_host: string
  enabled_hosts: string[]
  total_tools: number
  usage: TokenUsage
}

export interface ProviderItem {
  id: string
  name: string
  base_url: string
  model: string
  api_key_env: string
  masked_api_key: string
  has_key: boolean
}

export interface ProvidersResponse {
  active_provider: string
  compact_provider: string
  auto_compact_enabled: boolean
  auto_compact_threshold: number
  items: ProviderItem[]
}

export interface HostItem {
  host_id: string
  hostname: string
  port: number
  user: string
  key_path?: string
  password_env?: string
  has_password?: boolean
  description: string
  enabled: boolean
  is_default: boolean
  allowed_log_dirs: string[]
  allowed_services: string[]
}

export interface HostMetrics {
  host_id: string
  online: boolean
  error?: string
  load_1m?: string
  mem_used_mb?: number
  mem_total_mb?: number
  mem_percent?: number
  disk_used?: string
  disk_total?: string
  disk_percent?: number
  uptime?: string
  containers?: string
}

export interface MetricSnapshot {
  timestamp: string
  host_id: string
  load_1m: number
  mem_percent: number
  disk_percent: number
  containers: string
  status: string
}

export interface ToolEvent {
  id: string
  tool_name: string
  args: Record<string, unknown>
  status: 'running' | 'done' | 'rejected'
  sensitive?: boolean
  duration_ms?: number
  output?: string
}

export interface ApprovalRequest {
  approval_id: string
  tool_name: string
  args: Record<string, unknown>
  resolved?: 'approved' | 'rejected'
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  tools?: ToolEvent[]
  routedTools?: { active: string[]; total: number }
  usage?: TokenUsage
  duration_ms?: number
  approval?: ApprovalRequest
  streaming?: boolean
}

export interface RunbookItem {
  id: string
  title: string
  host: string
  symptoms: string
  root_cause: string
  solution: string
  updated_at: string
}

export interface AuditItem {
  timestamp: string
  host: string
  model: string
  tool: string
  args: Record<string, unknown>
  sensitive: boolean
  approved: boolean
  duration_ms: number
  result_preview: string
}

export interface SessionSummary {
  id: string
  title: string
  created_at: string
  updated_at: string
  usage: TokenUsage
  message_count: number
}
