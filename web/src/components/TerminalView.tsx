import { useEffect, useRef, useState } from 'react'
import { Terminal as XTerm } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { MessageSquareShare, Plug, RefreshCw, Trash2 } from 'lucide-react'
import { useT } from '../i18n'
import type { HostItem, Lang } from '../types'

interface Props {
  lang: Lang
  visible: boolean
  hosts: HostItem[]
  initialHostId: string
  onSendToAI: (prompt: string) => void
}

export function TerminalView({ lang, visible, hosts, initialHostId, onSendToAI }: Props) {
  const t = useT(lang)
  const enabledHosts = hosts.filter((h) => h.enabled)
  const [selectedHost, setSelectedHost] = useState(
    initialHostId || enabledHosts[0]?.host_id || 'test-01',
  )
  const [status, setStatus] = useState<'disconnected' | 'connecting' | 'connected'>('disconnected')
  const [connectSeq, setConnectSeq] = useState(0)
  const [hasSelection, setHasSelection] = useState(false)

  const containerRef = useRef<HTMLDivElement>(null)
  const termRef = useRef<XTerm | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const recentBufferRef = useRef<string>('')
  const selectedTextRef = useRef<string>('')

  useEffect(() => {
    if (initialHostId && initialHostId !== selectedHost) {
      setSelectedHost(initialHostId)
      setConnectSeq((n) => n + 1)
    }
  }, [initialHostId])

  // 切回终端 Tab 时自动重新适配尺寸并聚焦，不中断已有 SSH 会话
  useEffect(() => {
    if (visible && fitRef.current && termRef.current) {
      requestAnimationFrame(() => {
        fitRef.current?.fit()
        if (wsRef.current?.readyState === WebSocket.OPEN && termRef.current) {
          wsRef.current.send(
            JSON.stringify({ type: 'resize', cols: termRef.current.cols, rows: termRef.current.rows }),
          )
        }
        termRef.current?.focus()
      })
    }
  }, [visible])

  useEffect(() => {
    if (!containerRef.current || !selectedHost) return

    const term = new XTerm({
      cursorBlink: true,
      fontSize: 13.5,
      lineHeight: 1.35,
      fontFamily: '"JetBrains Mono", "Cascadia Code", Consolas, monospace',
      theme: {
        background: '#09090b',
        foreground: '#e4e4e7',
        cursor: '#fafafa',
        selectionBackground: 'rgba(161, 161, 170, 0.3)',
        black: '#18181b',
        red: '#f43f5e',
        green: '#10b981',
        yellow: '#f59e0b',
        blue: '#60a5fa',
        magenta: '#c084fc',
        cyan: '#22d3ee',
        white: '#e4e4e7',
      },
    })
    const fitAddon = new FitAddon()
    term.loadAddon(fitAddon)
    term.open(containerRef.current)
    fitAddon.fit()
    termRef.current = term
    fitRef.current = fitAddon
    recentBufferRef.current = ''
    selectedTextRef.current = ''

    const selDisp = term.onSelectionChange(() => {
      const sel = term.getSelection().trim()
      if (sel) {
        selectedTextRef.current = sel
        setHasSelection(true)
      } else {
        setHasSelection(false)
      }
    })

    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${proto}//${window.location.host}/api/terminal/${encodeURIComponent(selectedHost)}`
    setStatus('connecting')
    const ws = new WebSocket(wsUrl)
    wsRef.current = ws

    ws.onopen = () => {
      setStatus('connected')
      fitAddon.fit()
      ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
      term.focus()
    }

    ws.onmessage = (evt) => {
      const text = typeof evt.data === 'string' ? evt.data : ''
      term.write(text)
      // 保留最近 4000 字符纯文本，供「发给 AI 诊断」一键使用
      const stripped = text.replace(/\x1b\[[0-9;?]*[ -/]*[@-~]/g, '')
      recentBufferRef.current = (recentBufferRef.current + stripped).slice(-4000)
    }

    ws.onclose = () => {
      setStatus('disconnected')
      term.write('\r\n\x1b[90m[SSH session closed]\x1b[0m\r\n')
    }

    ws.onerror = () => {
      setStatus('disconnected')
    }

    const inputDisp = term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'input', data }))
      }
    })

    const ro = new ResizeObserver(() => {
      fitAddon.fit()
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
      }
    })
    ro.observe(containerRef.current)

    return () => {
      ro.disconnect()
      selDisp.dispose()
      inputDisp.dispose()
      ws.close()
      term.dispose()
      termRef.current = null
      fitRef.current = null
      wsRef.current = null
    }
  }, [selectedHost, connectSeq])

  const handleAskAI = () => {
    const liveSel = termRef.current?.getSelection()?.trim()
    const snippet = (liveSel || selectedTextRef.current || recentBufferRef.current.slice(-2000)).trim()
    if (!snippet) return
    const prompt =
      lang === 'en'
        ? `Analyze this live terminal output from host \`${selectedHost}\` and tell me if there are any issues or recommended actions:\n\n\`\`\`\n${snippet}\n\`\`\``
        : `请帮我分析主机 \`${selectedHost}\` 的这段实时终端输出，判断是否有异常并给出建议：\n\n\`\`\`\n${snippet}\n\`\`\``
    onSendToAI(prompt)
  }

  return (
    <div className="flex h-full flex-col overflow-hidden bg-[#09090b]">
      <header className="flex items-center justify-between border-b border-zinc-800/80 px-5 py-3">
        <div className="flex items-center gap-3">
          <h1 className="text-sm font-semibold tracking-tight text-zinc-100">{t.terminal_title}</h1>
          <select
            value={selectedHost}
            onChange={(e) => setSelectedHost(e.target.value)}
            className="rounded-md border border-zinc-800 bg-zinc-950 px-2.5 py-1 font-mono text-xs text-zinc-200 outline-none focus:border-zinc-600"
          >
            {enabledHosts.map((h) => (
              <option key={h.host_id} value={h.host_id}>
                {h.host_id} ({h.user}@{h.hostname})
              </option>
            ))}
          </select>
          <span className="inline-flex items-center gap-1.5 font-mono text-[11px]">
            <span
              className={`h-2 w-2 rounded-full ${
                status === 'connected'
                  ? 'bg-emerald-500'
                  : status === 'connecting'
                    ? 'animate-pulse bg-amber-400'
                    : 'bg-zinc-600'
              }`}
            />
            <span className="text-zinc-400">{status}</span>
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            onMouseDown={(e) => {
              // 防止点击按钮导致 xterm 失焦清空选区
              e.preventDefault()
            }}
            onClick={handleAskAI}
            className="inline-flex items-center gap-1.5 rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white"
            title={t.ask_ai_terminal_tip}
          >
            <MessageSquareShare className="h-3.5 w-3.5" />
            {hasSelection ? (lang === 'en' ? 'Send Selection to AI' : '发选中内容给 AI') : t.ask_ai_terminal}
          </button>
          <button
            onClick={() => termRef.current?.clear()}
            className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-[#111113] px-2.5 py-1.5 text-xs text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={() => setConnectSeq((n) => n + 1)}
            className="inline-flex items-center gap-1.5 rounded-md border border-zinc-800 bg-[#111113] px-2.5 py-1.5 text-xs text-zinc-300 hover:border-zinc-700 hover:text-zinc-100"
          >
            {status === 'disconnected' ? <Plug className="h-3.5 w-3.5" /> : <RefreshCw className="h-3.5 w-3.5" />}
            {t.reconnect}
          </button>
        </div>
      </header>

      <div className="relative flex-1 overflow-hidden p-3">
        <div ref={containerRef} className="h-full w-full" />
      </div>
    </div>
  )
}
