import { apiFetch as fetch } from './auth'
import { Costs } from './Costs'
import { Wallet } from 'lucide-react'
import { Picker } from './components/Picker'
import { useCallback, useEffect, useState } from 'react'
import {
  BookOpen,
  ClipboardList,
  Globe,
  Loader2,
  MessageSquare,
  Minimize2,
  Plus,
  RotateCcw,
  Server,
  SlidersHorizontal,
  SquareTerminal,
  Terminal,
  Trash2,
} from 'lucide-react'
import { AuditView } from './components/AuditView'
import { ChatView } from './components/ChatView'
import { HostsView } from './components/HostsView'
import { RunbooksView } from './components/RunbooksView'
import { SettingsView } from './components/SettingsView'
import { TerminalView } from './components/TerminalView'
import { useT } from './i18n'
import type {
  AppInfo,
  AuditItem,
  ChatMessage,
  HostItem,
  HostMetrics,
  Lang,
  MetricSnapshot,
  ProvidersResponse,
  RunbookItem,
  SessionSummary,
} from './types'

type Tab = 'costs' | 'chat' | 'terminal' | 'hosts' | 'runbooks' | 'audit' | 'settings'

export default function App() {
  const [lang, setLang] = useState<Lang>(() => {
    const saved = localStorage.getItem('opspilot_lang')
    if (saved === 'en' || saved === 'zh') return saved
    return navigator.language.toLowerCase().startsWith('zh') ? 'zh' : 'en'
  })
  const t = useT(lang)

  const [tab, setTab] = useState<Tab>(() => window.location.hash === '#hosts' ? 'hosts' : 'chat')
  const [terminalHostId, setTerminalHostId] = useState<string>('')
  const [terminalMounted, setTerminalMounted] = useState(false)
  const [info, setInfo] = useState<AppInfo | null>(null)
  const [providers, setProviders] = useState<ProvidersResponse | null>(null)
  const [hosts, setHosts] = useState<HostItem[]>([])
  const [metricsMap, setMetricsMap] = useState<Record<string, HostMetrics>>({})
  const [history, setHistory] = useState<MetricSnapshot[]>([])
  const [loadingMetrics, setLoadingMetrics] = useState<Record<string, boolean>>({})
  const [runbooks, setRunbooks] = useState<RunbookItem[]>([])
  const [audits, setAudits] = useState<AuditItem[]>([])
  const [sessions, setSessions] = useState<SessionSummary[]>([])
  const [activeSessionId, setActiveSessionId] = useState<string>('')
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [isStreaming, setIsStreaming] = useState(false)
  const [isCompacting, setIsCompacting] = useState(false)

  const toggleLang = () => {
    const next: Lang = lang === 'en' ? 'zh' : 'en'
    setLang(next)
    localStorage.setItem('opspilot_lang', next)
  }

  const refreshInfo = useCallback(async () => {
    const r = await fetch('/api/info')
    if (r.ok) setInfo(await r.json())
  }, [])

  const refreshProviders = useCallback(async () => {
    const r = await fetch('/api/providers')
    if (r.ok) setProviders(await r.json())
  }, [])

  const refreshHosts = useCallback(async () => {
    const r = await fetch('/api/hosts')
    if (r.ok) {
      const data = await r.json()
      setHosts(data.hosts || [])
    }
  }, [])

  const refreshHistory = useCallback(async () => {
    const r = await fetch('/api/metrics/history?days=7')
    if (r.ok) {
      const data = await r.json()
      setHistory(data.items || [])
    }
  }, [])

  const refreshRunbooks = useCallback(async () => {
    const r = await fetch('/api/runbooks')
    if (r.ok) {
      const data = await r.json()
      setRunbooks(data.items || [])
    }
  }, [])

  const refreshAudits = useCallback(async () => {
    const r = await fetch('/api/audit?limit=80')
    if (r.ok) {
      const data = await r.json()
      setAudits(data.items || [])
    }
  }, [])

  const loadSession = useCallback(async (sessionId: string) => {
    const r = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`)
    if (r.ok) {
      const data = await r.json()
      setActiveSessionId(data.id)
      setMessages(data.ui_messages || [])
      setInfo((prev) => (prev && data.usage ? { ...prev, usage: data.usage } : prev))
    }
  }, [])

  const refreshSessions = useCallback(
    async (autoSelect = false) => {
      const r = await fetch('/api/sessions')
      if (r.ok) {
        const data = await r.json()
        const list: SessionSummary[] = data.items || []
        setSessions(list)
        if (autoSelect && list.length > 0) {
          await loadSession(list[0].id)
        }
      }
    },
    [loadSession],
  )

  useEffect(() => {
    refreshInfo()
    refreshProviders()
    refreshHosts()
    refreshHistory()
    refreshRunbooks()
    refreshAudits()
    refreshSessions(true)
  }, [refreshInfo, refreshProviders, refreshHosts, refreshHistory, refreshRunbooks, refreshAudits, refreshSessions])

  const handleNewSession = async () => {
    if (isStreaming) return
    const r = await fetch('/api/sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: lang === 'zh' ? '新会话' : 'New Session' }),
    })
    if (r.ok) {
      const data = await r.json()
      const created: SessionSummary = data.session
      setSessions((prev) => [created, ...prev])
      setActiveSessionId(created.id)
      setMessages([])
      setInfo((prev) => (prev ? { ...prev, usage: created.usage } : prev))
      setTab('chat')
    }
  }

  const handleDeleteSession = async (e: React.MouseEvent, sessionId: string) => {
    e.stopPropagation()
    if (isStreaming) return
    await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' })
    const remaining = sessions.filter((s) => s.id !== sessionId)
    if (remaining.length === 0) {
      await handleNewSession()
    } else {
      setSessions(remaining)
      if (activeSessionId === sessionId) {
        await loadSession(remaining[0].id)
      }
    }
  }

  const probeHost = async (hostId: string) => {
    setLoadingMetrics((prev) => ({ ...prev, [hostId]: true }))
    try {
      const r = await fetch(`/api/hosts/${encodeURIComponent(hostId)}/metrics`, { method: 'POST' })
      if (r.ok) {
        const data: HostMetrics = await r.json()
        setMetricsMap((prev) => ({ ...prev, [hostId]: data }))
        refreshHistory()
      }
    } finally {
      setLoadingMetrics((prev) => ({ ...prev, [hostId]: false }))
    }
  }

  const probeAllHosts = async () => {
    const enabled = hosts.filter((h) => h.enabled)
    await Promise.all(enabled.map((h) => probeHost(h.host_id)))
  }

  const handlePrefsChange = async (prefs: {
    active_provider?: string
    compact_provider?: string
    auto_compact_enabled?: boolean
    auto_compact_threshold?: number
  }) => {
    const r = await fetch('/api/providers/preferences', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(prefs),
    })
    if (r.ok) {
      await Promise.all([refreshProviders(), refreshInfo()])
    }
  }

  const handleToggleThinking = async () => {
    if (!info) return
    const next = !info.enable_thinking
    const r = await fetch('/api/settings/thinking', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: next }),
    })
    if (r.ok) setInfo({ ...info, enable_thinking: next })
  }

  const handleCompact = async () => {
    if (isStreaming || isCompacting) return
    setIsCompacting(true)
    try {
      const r = await fetch('/api/compact', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: activeSessionId }),
      })
      if (r.ok) {
        const res = await r.json()
        const notice = res.compacted
          ? t.compacted_banner(res.before_messages, res.after_messages, res.compact_model || '')
          : t.compact_skip
        setMessages((prev) => [...prev, { id: crypto.randomUUID(), role: 'system', content: notice }])
        refreshInfo()
      }
    } finally {
      setIsCompacting(false)
    }
  }

  const handleReset = async () => {
    if (isStreaming) return
    await fetch('/api/reset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: activeSessionId }),
    })
    setMessages([])
    refreshInfo()
  }

  const handleApprove = async (approvalId: string, approved: boolean) => {
    setMessages((prev) =>
      prev.map((m) =>
        m.approval?.approval_id === approvalId
          ? { ...m, approval: { ...m.approval, resolved: approved ? 'approved' : 'rejected' } }
          : m,
      ),
    )
    await fetch(`/api/approval/${encodeURIComponent(approvalId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approved }),
    })
  }

  const handleSend = async (text: string) => {
    const userMsg: ChatMessage = { id: crypto.randomUUID(), role: 'user', content: text }
    const assistantId = crypto.randomUUID()
    const assistantMsg: ChatMessage = {
      id: assistantId,
      role: 'assistant',
      content: '',
      tools: [],
      streaming: true,
    }
    setMessages((prev) => [...prev, userMsg, assistantMsg])
    setIsStreaming(true)

    try {
      const resp = await fetch('/api/chat/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, session_id: activeSessionId }),
      })
      if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`)

      const reader = resp.body.getReader()
      const decoder = new TextDecoder('utf-8')
      let buffer = ''

      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const parts = buffer.split('\n\n')
        buffer = parts.pop() || ''

        for (const chunk of parts) {
          const line = chunk.trim()
          if (!line.startsWith('data:')) continue
          const evt = JSON.parse(line.slice(5).trim())

          setMessages((prev) =>
            prev.map((m) => {
              if (m.id !== assistantId) return m
              if (evt.type === 'route') return { ...m, routedTools: { active: evt.active, total: evt.total } }
              if (evt.type === 'token') return { ...m, content: m.content + evt.content }
              if (evt.type === 'tool_start') {
                return {
                  ...m,
                  tools: [
                    ...(m.tools || []),
                    {
                      id: `${evt.tool_name}-${Date.now()}-${Math.random()}`,
                      tool_name: evt.tool_name,
                      args: evt.args,
                      status: 'running' as const,
                    },
                  ],
                }
              }
              if (evt.type === 'approval_required') {
                return {
                  ...m,
                  approval: {
                    approval_id: evt.approval_id,
                    tool_name: evt.tool_name,
                    args: evt.args,
                  },
                }
              }
              if (evt.type === 'tool_end') {
                const existing = [...(m.tools || [])]
                const idx = existing.findIndex((item) => item.tool_name === evt.tool_name && item.status === 'running')
                const finished = {
                  id: idx >= 0 ? existing[idx].id : `${evt.tool_name}-${Date.now()}`,
                  tool_name: evt.tool_name,
                  args: evt.args,
                  status: evt.approved ? ('done' as const) : ('rejected' as const),
                  sensitive: evt.sensitive,
                  duration_ms: evt.duration_ms,
                  output: evt.output,
                }
                if (idx >= 0) existing[idx] = finished
                else existing.push(finished)
                return { ...m, tools: existing }
              }
              if (evt.type === 'done') {
                return { ...m, streaming: false, usage: evt.turn_usage, duration_ms: evt.duration_ms }
              }
              if (evt.type === 'error') {
                return { ...m, streaming: false, content: m.content + `\n\n> Error: ${evt.message}` }
              }
              return m
            }),
          )

          if (evt.type === 'done' && evt.session_usage) {
            setInfo((prev) => (prev ? { ...prev, usage: evt.session_usage } : prev))
            if (evt.session_id) setActiveSessionId(evt.session_id)
          }
        }
      }
    } catch (err) {
      setMessages((prev) =>
        prev.map((m) => (m.id === assistantId ? { ...m, streaming: false, content: `Error: ${String(err)}` } : m)),
      )
    } finally {
      setIsStreaming(false)
      refreshAudits()
      refreshRunbooks()
      refreshInfo()
      refreshSessions(false)
    }
  }

  const navItems: { id: Tab; label: string; icon: typeof Terminal; badge?: number }[] = [
    { id: 'chat', label: t.nav_console, icon: Terminal },
    { id: 'terminal', label: t.nav_terminal, icon: SquareTerminal },
    { id: 'hosts', label: t.nav_hosts, icon: Server, badge: hosts.filter((h) => h.enabled).length },
    { id: 'runbooks', label: t.nav_runbooks, icon: BookOpen, badge: runbooks.length },
    { id: 'audit', label: t.nav_audit, icon: ClipboardList, badge: audits.length },
    { id: 'costs', label: lang === 'en' ? 'Costs' : '费用看板', icon: Wallet },
    { id: 'settings', label: t.nav_settings, icon: SlidersHorizontal },
  ]

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[#09090b] text-zinc-100">
      {/* Minimal Monochrome Sidebar */}
      <aside className="flex w-60 shrink-0 flex-col justify-between border-r border-zinc-800/80 bg-[#0c0c0e]">
        <div>
          <div className="flex items-center justify-between border-b border-zinc-800/80 px-4 py-3.5">
            <div className="flex items-center gap-2">
              <div className="flex h-6 w-6 items-center justify-center rounded bg-zinc-100 font-mono text-xs font-bold text-zinc-950">
                O
              </div>
              <span className="text-sm font-semibold tracking-tight text-zinc-100">OpsPilot</span>
            </div>
            <button className="text-xs text-zinc-400 hover:text-white" onClick={async () => {
              try { await fetch('/api/logout', {method:'POST'}) }
              finally {
                sessionStorage.removeItem('ops-token')
                window.dispatchEvent(new Event('ops-login'))
              }
            }}>{lang === 'en' ? 'Sign out' : '退出'}</button>
            <button
              onClick={toggleLang}
              className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900 px-1.5 py-0.5 font-mono text-[10px] text-zinc-400 transition hover:border-zinc-700 hover:text-zinc-200"
              title="Switch Language"
            >
              <Globe className="h-2.5 w-2.5" />
              {lang === 'en' ? '中文' : 'EN'}
            </button>
          </div>

          {/* Hot Model Switcher */}
          {providers && providers.items.length > 0 && (
            <div className="border-b border-zinc-800/60 px-3 py-2.5">
              <Picker label={t.active_model} value={providers.active_provider}
                onChange={id => handlePrefsChange({ active_provider: id })}
                options={providers.items.map(p => ({ id: p.id, title: p.model, detail: p.name }))} />
            </div>
          )}

          <nav className="space-y-0.5 p-2.5">
            {navItems.map((item) => {
              const Icon = item.icon
              const active = tab === item.id
              return (
                <button
                  key={item.id}
                  onClick={() => {
                    if (item.id === 'terminal') setTerminalMounted(true)
                    setTab(item.id)
                  }}
                  className={`flex w-full items-center justify-between rounded-md px-2.5 py-2 text-xs font-medium transition ${
                    active
                      ? 'bg-zinc-800/90 text-zinc-100'
                      : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200'
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon className="h-3.5 w-3.5" />
                    {item.label}
                  </span>
                  {item.badge !== undefined && item.badge > 0 && (
                    <span className="font-mono text-[10px] text-zinc-500">{item.badge}</span>
                  )}
                </button>
              )
            })}
          </nav>

          {/* Persistent Multi-Session List */}
          <div className="flex min-h-0 flex-1 flex-col border-t border-zinc-800/70 px-2.5 pt-2.5">
            <div className="mb-1.5 flex items-center justify-between px-1">
              <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                {t.sessions_label}
              </span>
              <button
                disabled={isStreaming}
                onClick={handleNewSession}
                className="inline-flex items-center gap-0.5 rounded border border-zinc-800 bg-zinc-900 px-1.5 py-0.5 text-[10px] text-zinc-300 transition hover:border-zinc-700 hover:text-zinc-100 disabled:opacity-40"
              >
                <Plus className="h-2.5 w-2.5" />
                {t.new_session}
              </button>
            </div>
            <div className="max-h-56 space-y-0.5 overflow-y-auto pr-0.5">
              {sessions.map((s) => {
                const isActive = s.id === activeSessionId
                return (
                  <div
                    key={s.id}
                    onClick={() => {
                      if (!isStreaming) {
                        setTab('chat')
                        loadSession(s.id)
                      }
                    }}
                    className={`group flex cursor-pointer items-center justify-between rounded-md px-2 py-1.5 text-xs transition ${
                      isActive
                        ? 'bg-zinc-800/80 text-zinc-100'
                        : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200'
                    }`}
                  >
                    <span className="flex items-center gap-2 overflow-hidden">
                      <MessageSquare className="h-3 w-3 shrink-0 text-zinc-500" />
                      <span className="truncate">{s.title}</span>
                    </span>
                    <button
                      onClick={(e) => handleDeleteSession(e, s.id)}
                      className="ml-1 shrink-0 rounded p-0.5 text-zinc-600 opacity-0 transition hover:text-rose-400 group-hover:opacity-100"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                )
              })}
            </div>
          </div>
        </div>

        {/* Footer Controls */}
        <div className="space-y-2.5 border-t border-zinc-800/80 p-3 text-xs">
          <div className="rounded-md border border-zinc-800/80 bg-[#111113] px-3 py-2">
            <div className="flex items-center justify-between text-[11px] text-zinc-500">
              <span>{t.tokens_label}</span>
              <span className="font-mono text-zinc-200">
                {info?.usage.total_tokens.toLocaleString() || 0}
              </span>
            </div>
            <div className="mt-1 flex justify-between font-mono text-[10px] text-zinc-600">
              <span>
                {t.tokens_in}: {info?.usage.prompt_tokens.toLocaleString() || 0}
              </span>
              <span>
                {t.tokens_out}: {info?.usage.completion_tokens.toLocaleString() || 0}
              </span>
            </div>
          </div>

          <div className="flex items-center justify-between px-1 text-[11px] text-zinc-400">
            <span>{t.thinking}</span>
            <button
              onClick={handleToggleThinking}
              className={`relative h-4 w-7 rounded-full transition ${
                info?.enable_thinking ? 'bg-zinc-200' : 'bg-zinc-800'
              }`}
            >
              <span
                className={`absolute top-0.5 left-0.5 h-3 w-3 rounded-full transition ${
                  info?.enable_thinking ? 'translate-x-3 bg-zinc-950' : 'bg-zinc-400'
                }`}
              />
            </button>
          </div>

          <div className="grid grid-cols-2 gap-1.5">
            <button
              disabled={isStreaming || isCompacting}
              onClick={handleCompact}
              className="inline-flex items-center justify-center gap-1 rounded-md border border-zinc-800 bg-[#111113] py-1.5 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:text-zinc-100 disabled:opacity-40"
            >
              {isCompacting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Minimize2 className="h-3 w-3" />}
              {isCompacting ? t.compacting : t.compact}
            </button>
            <button
              disabled={isStreaming}
              onClick={handleReset}
              className="inline-flex items-center justify-center gap-1 rounded-md border border-zinc-800 bg-[#111113] py-1.5 text-[11px] text-zinc-400 transition hover:border-zinc-700 hover:text-zinc-200 disabled:opacity-40"
            >
              <RotateCcw className="h-3 w-3" />
              {t.reset}
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 overflow-hidden">
        {tab === 'costs' && providers && <Costs providers={providers} en={lang === 'en'} />}
        {tab === 'chat' && (
          <ChatView
            lang={lang}
            messages={messages}
            isStreaming={isStreaming}
            defaultHost={info?.default_host || 'test-01'}
            onSend={handleSend}
            onApprove={handleApprove}
          />
        )}
        {terminalMounted && (
          <div className={tab === 'terminal' ? 'h-full w-full' : 'hidden'}>
            <TerminalView
              lang={lang}
              visible={tab === 'terminal'}
              hosts={hosts}
              initialHostId={terminalHostId || info?.default_host || 'test-01'}
              onSendToAI={(prompt) => {
                setTab('chat')
                handleSend(prompt)
              }}
            />
          </div>
        )}
        {tab === 'hosts' && (
          <HostsView
            lang={lang}
            hosts={hosts}
            metricsMap={metricsMap}
            history={history}
            loadingIds={loadingMetrics}
            onProbe={probeHost}
            onProbeAll={probeAllHosts}
            onInspectHost={(hid) => {
              setTab('chat')
              handleSend(`/inspect ${hid}`)
            }}
            onOpenTerminal={(hid) => {
              setTerminalHostId(hid)
              setTerminalMounted(true)
              setTab('terminal')
            }}
            onRefreshHosts={async () => {
              await Promise.all([refreshHosts(), refreshInfo()])
            }}
          />
        )}
        {tab === 'runbooks' && (
          <RunbooksView
            lang={lang}
            items={runbooks}
            onCreate={async (data) => {
              await fetch('/api/runbooks', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(data),
              })
              await refreshRunbooks()
            }}
            onDelete={async (id) => {
              await fetch(`/api/runbooks/${encodeURIComponent(id)}`, { method: 'DELETE' })
              await refreshRunbooks()
            }}
          />
        )}
        {tab === 'audit' && <AuditView lang={lang} items={audits} onRefresh={refreshAudits} />}
        {tab === 'settings' && (
          <SettingsView
            lang={lang}
            data={providers}
            onRefresh={async () => {
              await Promise.all([refreshProviders(), refreshInfo()])
            }}
            onPrefsChange={handlePrefsChange}
          />
        )}
      </main>
    </div>
  )
}
