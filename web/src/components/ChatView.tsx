import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  ArrowUp,
  ChevronDown,
  ChevronRight,
  Loader2,
  ShieldAlert,
  Terminal,
} from 'lucide-react'
import { useT } from '../i18n'
import type { ChatMessage, Lang, ToolEvent } from '../types'

interface Props {
  lang: Lang
  messages: ChatMessage[]
  isStreaming: boolean
  defaultHost: string
  onSend: (text: string) => void
  onApprove: (approvalId: string, approved: boolean) => void
}

function ToolRow({ tool, lang }: { tool: ToolEvent; lang: Lang }) {
  const t = useT(lang)
  const [open, setOpen] = useState(false)
  return (
    <div className="overflow-hidden rounded-md border border-zinc-800/90 bg-[#0c0c0e] text-xs">
      <button
        onClick={() => setOpen(!open)}
        className="flex w-full items-center justify-between px-3 py-1.5 text-left transition hover:bg-zinc-900"
      >
        <div className="flex items-center gap-2 overflow-hidden">
          {open ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-zinc-500" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-zinc-500" />
          )}
          <span
            className={`h-1.5 w-1.5 shrink-0 rounded-full ${
              tool.status === 'running'
                ? 'animate-pulse bg-amber-400'
                : tool.status === 'done'
                  ? 'bg-emerald-500'
                  : 'bg-rose-500'
            }`}
          />
          <span className="font-mono font-medium text-zinc-200">{tool.tool_name}</span>
          <span className="truncate font-mono text-[11px] text-zinc-500">
            {JSON.stringify(tool.args)}
          </span>
        </div>
        <span className="ml-2 shrink-0 font-mono text-[11px] text-zinc-500">
          {tool.duration_ms !== undefined ? `${tool.duration_ms}ms` : '...'}
        </span>
      </button>
      {open && (
        <div className="border-t border-zinc-800/80 px-3 py-2.5 font-mono text-[11px]">
          <div className="mb-1 text-[10px] uppercase tracking-wider text-zinc-500">{t.params}</div>
          <pre className="mb-2 overflow-x-auto rounded bg-zinc-950 p-2 text-zinc-300">
            {JSON.stringify(tool.args, null, 2)}
          </pre>
          {tool.output && (
            <>
              <div className="mb-1 text-[10px] uppercase tracking-wider text-zinc-500">{t.output}</div>
              <pre className="max-h-52 overflow-auto whitespace-pre-wrap rounded bg-zinc-950 p-2 text-zinc-400">
                {tool.output}
              </pre>
            </>
          )}
        </div>
      )}
    </div>
  )
}

export function ChatView({ lang, messages, isStreaming, defaultHost, onSend, onApprove }: Props) {
  const t = useT(lang)
  const [input, setInput] = useState('')
  const bottomRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const submit = () => {
    const trimmed = input.trim()
    if (!trimmed || isStreaming) return
    onSend(trimmed)
    setInput('')
  }

  const quickPrompts = [
    { label: t.quick_parallel, prompt: lang === 'en' ? 'Parallel inspect all hosts using subagents and compare their health, memory, disk, and Docker containers.' : '用并发子 Agent 同时巡检所有主机，对比各台主机的负载、内存、磁盘和 Docker 容器状态。' },
    { label: t.quick_inspect(defaultHost), prompt: `/inspect ${defaultHost}` },
    { label: t.quick_docker, prompt: lang === 'en' ? 'Check Docker container CPU and memory usage.' : '看看现在哪些 Docker 容器占用内存和 CPU 最多？' },
    { label: t.quick_db, prompt: lang === 'en' ? `Diagnose MySQL and Redis status on ${defaultHost}.` : `帮我只读诊断一下 ${defaultHost} 上的 MySQL 和 Redis 状态。` },
    { label: t.quick_hitl, prompt: lang === 'en' ? `Run docker system df on ${defaultHost} to check disk usage.` : `帮我在 ${defaultHost} 上执行 docker system df 看看镜像占了多少磁盘。` },
  ]

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <div className="flex-1 overflow-y-auto px-6 py-6">
        {messages.length === 0 ? (
          <div className="mx-auto flex h-full max-w-2xl flex-col justify-center">
            <div className="mb-2 inline-flex w-fit items-center gap-2 rounded border border-zinc-800 bg-zinc-900/70 px-2.5 py-1 font-mono text-[11px] text-zinc-400">
              <Terminal className="h-3 w-3" />
              MCP · SSH Pool · Dynamic Routing
            </div>
            <h1 className="text-xl font-semibold tracking-tight text-zinc-100">{t.console_title}</h1>
            <p className="mt-1.5 text-xs leading-relaxed text-zinc-500">{t.console_subtitle}</p>

            <div className="mt-6 grid grid-cols-1 gap-2 sm:grid-cols-2">
              {quickPrompts.slice(0, 4).map((q) => (
                <button
                  key={q.label}
                  onClick={() => onSend(q.prompt)}
                  className="group flex items-center justify-between rounded-lg border border-zinc-800/90 bg-[#111113] px-3.5 py-3 text-left transition hover:border-zinc-700 hover:bg-zinc-900"
                >
                  <div className="overflow-hidden">
                    <div className="text-xs font-medium text-zinc-200">{q.label}</div>
                    <div className="mt-0.5 truncate font-mono text-[11px] text-zinc-500">{q.prompt}</div>
                  </div>
                  <ChevronRight className="ml-2 h-3.5 w-3.5 shrink-0 text-zinc-600 transition group-hover:translate-x-0.5 group-hover:text-zinc-300" />
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="mx-auto max-w-3xl space-y-6">
            {messages.map((msg) => {
              if (msg.role === 'system') {
                return (
                  <div
                    key={msg.id}
                    className="rounded-md border border-zinc-800 bg-zinc-900/50 px-3.5 py-2 font-mono text-[11px] text-zinc-400"
                  >
                    {msg.content}
                  </div>
                )
              }

              if (msg.role === 'user') {
                return (
                  <div key={msg.id} className="space-y-1">
                    <div className="font-mono text-[11px] text-zinc-500">{t.you}</div>
                    <div className="rounded-lg border border-zinc-800 bg-[#141417] px-4 py-2.5 text-sm leading-relaxed text-zinc-100 whitespace-pre-wrap">
                      {msg.content}
                    </div>
                  </div>
                )
              }

              return (
                <div key={msg.id} className="space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[11px] text-zinc-500">{t.assistant}</span>
                    {msg.routedTools && msg.routedTools.active.length < msg.routedTools.total && (
                      <span className="font-mono text-[11px] text-zinc-500">
                        {t.routed_prefix} {msg.routedTools.active.length}/{msg.routedTools.total} {t.routed_suffix}
                      </span>
                    )}
                  </div>

                  {msg.tools && msg.tools.length > 0 && (
                    <div className="space-y-1.5">
                      {msg.tools.map((tool) => (
                        <ToolRow key={tool.id} tool={tool} lang={lang} />
                      ))}
                    </div>
                  )}

                  {msg.approval && (
                    <div className="rounded-lg border border-amber-500/35 bg-amber-950/20 p-4">
                      <div className="flex items-center gap-2 text-xs font-medium text-amber-300">
                        <ShieldAlert className="h-4 w-4" />
                        <span>{t.approval_title}</span>
                      </div>
                      <div className="mt-2 font-mono text-xs text-zinc-300">
                        {t.approval_tool}: <span className="text-zinc-100">{msg.approval.tool_name}</span>
                      </div>
                      <pre className="mt-1.5 overflow-x-auto rounded bg-zinc-950 p-2.5 font-mono text-[11px] text-zinc-300">
                        {JSON.stringify(msg.approval.args, null, 2)}
                      </pre>
                      {!msg.approval.resolved ? (
                        <div className="mt-3 flex items-center gap-2">
                          <button
                            onClick={() => onApprove(msg.approval!.approval_id, true)}
                            className="rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white"
                          >
                            {t.approve}
                          </button>
                          <button
                            onClick={() => onApprove(msg.approval!.approval_id, false)}
                            className="rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-300 transition hover:border-rose-500/50 hover:text-rose-300"
                          >
                            {t.reject}
                          </button>
                        </div>
                      ) : (
                        <div className="mt-2.5 font-mono text-xs">
                          {msg.approval.resolved === 'approved' ? (
                            <span className="text-emerald-400">● {t.approved_done}</span>
                          ) : (
                            <span className="text-rose-400">● {t.rejected_done}</span>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {msg.content ? (
                    <div className="md-content text-sm">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
                    </div>
                  ) : msg.streaming ? (
                    <div className="flex items-center gap-2 font-mono text-xs text-zinc-500">
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      <span>{t.thinking_status}</span>
                    </div>
                  ) : null}

                  {msg.usage && msg.usage.total_tokens > 0 && (
                    <div className="flex items-center gap-3 pt-1 font-mono text-[11px] text-zinc-600">
                      <span>
                        {t.tokens_in} {msg.usage.prompt_tokens} · {t.tokens_out} {msg.usage.completion_tokens}
                      </span>
                      {msg.duration_ms && <span>{(msg.duration_ms / 1000).toFixed(1)}s</span>}
                    </div>
                  )}
                </div>
              )
            })}
            <div ref={bottomRef} />
          </div>
        )}
      </div>

      {/* Composer */}
      <div className="border-t border-zinc-800/80 bg-[#09090b] px-6 py-4">
        <div className="mx-auto max-w-3xl">
          <div className="mb-2 flex flex-wrap gap-1.5">
            {quickPrompts.map((q) => (
              <button
                key={q.label}
                disabled={isStreaming}
                onClick={() => onSend(q.prompt)}
                className="rounded-md border border-zinc-800/90 bg-[#111113] px-2.5 py-1 text-[11px] text-zinc-400 transition hover:border-zinc-700 hover:text-zinc-200 disabled:opacity-40"
              >
                {q.label}
              </button>
            ))}
          </div>
          <div className="flex items-end gap-2 rounded-lg border border-zinc-800 bg-[#111113] p-2 focus-within:border-zinc-600">
            <textarea
              rows={1}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  submit()
                }
              }}
              placeholder={t.placeholder}
              className="max-h-36 flex-1 resize-none bg-transparent px-2 py-1 text-sm text-zinc-100 placeholder-zinc-600 outline-none"
            />
            <button
              disabled={!input.trim() || isStreaming}
              onClick={submit}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-zinc-100 text-zinc-950 transition hover:bg-white disabled:bg-zinc-800 disabled:text-zinc-600"
            >
              {isStreaming ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
