import { apiFetch as fetch } from '../auth'
import { HardwarePanel, type Completed } from './HardwarePanel'
import { DeepCheck } from './DeepCheck'
import { useState } from 'react'
import { Loader2, Pencil, Play, Plus, RefreshCw, Server, Terminal, Trash2, X } from 'lucide-react'
import { useT } from '../i18n'
import type { HostItem, HostMetrics, Lang, MetricSnapshot } from '../types'

interface Props {
  lang: Lang
  hosts: HostItem[]
  metricsMap: Record<string, HostMetrics>
  history: MetricSnapshot[]
  loadingIds: Record<string, boolean>
  onProbe: (hostId: string) => void
  onProbeAll: () => void
  onInspectHost: (hostId: string) => void
  onOpenTerminal: (hostId: string) => void
  onRefreshHosts: () => Promise<void>
}

function Meter({ pct, label, detail }: { pct: number; label: string; detail: string }) {
  const bar = pct >= 85 ? 'bg-rose-500' : pct >= 70 ? 'bg-amber-400' : 'bg-emerald-500'
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs">
        <span className="text-zinc-500">{label}</span>
        <span className="font-mono text-zinc-300">
          {detail} <span className="text-zinc-500">({pct.toFixed(0)}%)</span>
        </span>
      </div>
      <div className="h-1 w-full overflow-hidden rounded-full bg-zinc-800">
        <div className={`h-full transition-all duration-300 ${bar}`} style={{ width: `${Math.min(100, pct)}%` }} />
      </div>
    </div>
  )
}

export function HostsView({
  lang,
  hosts,
  metricsMap,
  history,
  loadingIds,
  onProbe,
  onProbeAll,
  onInspectHost,
  onOpenTerminal,
  onRefreshHosts,
}: Props) {
  const t = useT(lang)
  const [completed, setCompleted] = useState<Completed>()
  const [filter, setFilter] = useState('')
  const [showModal, setShowModal] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [testResult, setTestResult] = useState<{ loading?: boolean; ok?: boolean; msg?: string } | null>(null)
  const [form, setForm] = useState({
    host_id: '',
    hostname: '',
    port: 22,
    user: 'root',
    password: '',
    password_env: '',
    key_path: '',
    description: '',
    allowed_log_dirs: '/var/log,/data/logs',
    allowed_services: 'docker,nginx,mysql,redis',
    enabled: true,
    is_default: false,
  })

  const openCreate = () => {
    setEditingId(null)
    setTestResult(null)
    setForm({
      host_id: '',
      hostname: '',
      port: 22,
      user: 'root',
      password: '',
      password_env: '',
      key_path: '',
      description: '',
      allowed_log_dirs: '/var/log,/data/logs',
      allowed_services: 'docker,nginx,mysql,redis',
      enabled: true,
      is_default: hosts.length === 0,
    })
    setShowModal(true)
  }

  const openEdit = (h: HostItem) => {
    setEditingId(h.host_id)
    setTestResult(null)
    setForm({
      host_id: h.host_id,
      hostname: h.hostname,
      port: h.port,
      user: h.user,
      password: '',
      password_env: h.password_env || '',
      key_path: h.key_path || '',
      description: h.description || '',
      allowed_log_dirs: (h.allowed_log_dirs || []).join(','),
      allowed_services: (h.allowed_services || []).join(','),
      enabled: h.enabled,
      is_default: h.is_default,
    })
    setShowModal(true)
  }

  const handleTestHost = async () => {
    setTestResult({ loading: true })
    try {
      const r = await fetch('/api/hosts/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          host_id: form.host_id,
          hostname: form.hostname,
          port: Number(form.port) || 22,
          user: form.user,
          password: form.password,
          password_env: form.password_env,
          key_path: form.key_path,
        }),
      })
      const res = await r.json()
      setTestResult({
        loading: false,
        ok: res.ok,
        msg: res.ok
          ? `OK (${res.latency_ms}ms) · ${res.remote_hostname || form.hostname}`
          : res.error || 'Connection failed',
      })
    } catch (e) {
      setTestResult({ loading: false, ok: false, msg: String(e) })
    }
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    const saved = await fetch('/api/hosts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...form,
        port: Number(form.port) || 22,
        allowed_log_dirs: form.allowed_log_dirs
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
        allowed_services: form.allowed_services
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      }),
    })
    if (!saved.ok) {
      alert((await saved.json()).detail || 'Save failed')
      return
    }
    setShowModal(false)
    await onRefreshHosts()
  }

  const handleDelete = async (hostId: string) => {
    await fetch(`/api/hosts/${encodeURIComponent(hostId)}`, { method: 'DELETE' })
    await onRefreshHosts()
  }

  const visible = hosts.filter(
    (h) =>
      h.host_id.toLowerCase().includes(filter.toLowerCase()) ||
      h.hostname.includes(filter) ||
      h.description.toLowerCase().includes(filter.toLowerCase()),
  )

  return (
    <div className="inventory flex h-full flex-col overflow-hidden">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/80 px-6 py-4">
        <div>
          <h1 className="text-base font-semibold tracking-tight text-zinc-100">{t.hosts_title}</h1>
          <p className="mt-0.5 text-xs text-zinc-500">{t.hosts_sub}</p>
        </div>
        <div className="flex items-center gap-2">
          <input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder={t.hosts_search}
            className="w-48 rounded-md border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-zinc-200 placeholder-zinc-600 outline-none focus:border-zinc-600"
          />
          <button
            onClick={onProbeAll}
            className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border border-zinc-800 bg-[#111113] px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-zinc-700 hover:bg-zinc-900"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {t.probe_all}
          </button>
          <button
            onClick={openCreate}
            className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white"
          >
            <Plus className="h-3.5 w-3.5" />
            {t.add_host}
          </button>
        </div>
      </header>

      <div className="flex-1 space-y-6 overflow-y-auto p-6">
        <HardwarePanel hosts={hosts} lang={lang} completed={completed} />
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {visible.map((host) => {
            const m = metricsMap[host.host_id]
            const loading = !!loadingIds[host.host_id]
            return (
              <div
                key={host.host_id}
                className="host-card flex min-w-0 flex-col justify-between rounded-xl border border-zinc-800 bg-[#111113] p-5"
              >
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-zinc-800 bg-zinc-950 text-zinc-400">
                        <Server className="h-4 w-4" />
                      </div>
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-sm font-semibold text-zinc-100">{host.host_id}</span>
                          {host.is_default && (
                            <span className="rounded border border-zinc-700 bg-zinc-800/80 px-1.5 py-0.5 font-mono text-[10px] text-zinc-300">
                              {t.default_badge}
                            </span>
                          )}
                          {!host.enabled && (
                            <span className="rounded border border-zinc-800 px-1.5 py-0.5 font-mono text-[10px] text-zinc-500">
                              {t.disabled_badge}
                            </span>
                          )}
                        </div>
                        <div className="font-mono text-xs text-zinc-500">
                          {host.user}@{host.hostname}:{host.port}
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <div className="flex items-center gap-1.5 font-mono text-xs">
                        <span
                          className={`h-2 w-2 rounded-full ${
                            !m ? 'bg-zinc-600' : m.online ? 'bg-emerald-500' : 'bg-rose-500'
                          }`}
                        />
                        <span className={!m ? 'text-zinc-500' : m.online ? 'text-emerald-400' : 'text-rose-400'}>
                          {!m ? t.unprobed : m.online ? t.online : t.offline}
                        </span>
                      </div>
                      <button
                        onClick={() => openEdit(host)}
                        className="rounded border border-zinc-800 p-1 text-zinc-500 transition hover:border-zinc-700 hover:text-zinc-200"
                        title={t.edit}
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                      <button
                        onClick={() => handleDelete(host.host_id)}
                        className="rounded border border-zinc-800 p-1 text-zinc-500 transition hover:border-rose-500/40 hover:text-rose-400"
                        title={t.delete}
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>

                  <p className="mt-3 text-[13px] leading-5 text-zinc-400">{host.description || '—'}</p>

                  {m && m.online ? (
                    <div className="mt-4 space-y-3 rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-3.5">
                      <div className="grid grid-cols-3 gap-2 font-mono text-xs text-zinc-400">
                        <div>
                          {t.load}: <span className="text-zinc-100">{m.load_1m}</span>
                        </div>
                        <div>
                          {t.containers}: <span className="text-zinc-100">{m.containers}</span>
                        </div>
                        <div className="truncate text-right text-[11px] text-zinc-500">{m.uptime}</div>
                      </div>
                      <Meter
                        pct={m.mem_percent || 0}
                        label={t.memory}
                        detail={`${m.mem_used_mb}/${m.mem_total_mb} MiB`}
                      />
                      <Meter
                        pct={m.disk_percent || 0}
                        label={t.disk}
                        detail={`${m.disk_used}/${m.disk_total}`}
                      />
                    </div>
                  ) : m && !m.online ? (
                    <div className="mt-4 rounded-md border border-rose-500/25 bg-rose-950/20 p-3 font-mono text-xs text-rose-300">
                      {m.error}
                    </div>
                  ) : (
                    <div className="mt-4 rounded-lg bg-zinc-950/50 p-3 text-xs text-zinc-400">
                      {t.probe_hint}
                    </div>
                  )}
                </div>

                <div className="host-actions mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-zinc-800/80 pt-3.5">
                  <div className="flex min-w-0 flex-wrap gap-1">
                    {host.allowed_services.slice(0, 3).map((svc) => (
                      <span
                        key={svc}
                        className="rounded border border-zinc-800 bg-zinc-950 px-1.5 py-0.5 font-mono text-[10px] text-zinc-500"
                      >
                        {svc}
                      </span>
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <DeepCheck onReport={setCompleted} host={host} lang={lang} />
                    <button
                      disabled={!host.enabled}
                      onClick={() => onOpenTerminal(host.host_id)}
                      className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 font-mono text-xs text-zinc-300 transition hover:border-zinc-700 hover:text-zinc-100 disabled:opacity-40"
                    >
                      <Terminal className="h-3 w-3" />
                      {t.ssh_btn}
                    </button>
                    <button
                      disabled={!host.enabled || loading}
                      onClick={() => onProbe(host.host_id)}
                      className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-300 transition hover:border-zinc-700 hover:text-zinc-100 disabled:opacity-40"
                    >
                      <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
                      {t.probe}
                    </button>
                    <button
                      disabled={!host.enabled}
                      onClick={() => onInspectHost(host.host_id)}
                      className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white disabled:opacity-40"
                    >
                      <Play className="h-3 w-3" />
                      {t.inspect}
                    </button>
                  </div>
                </div>
              </div>
            )
          })}
        </div>

        {/* SQLite Metric Snapshots History Table */}
        {history.length > 0 && (
          <section className="overflow-hidden rounded-lg border border-zinc-800 bg-[#111113]">
            <div className="border-b border-zinc-800 px-4 py-2.5 text-xs font-medium text-zinc-400">
              {t.history_snapshots} (SQLite)
            </div>
            <table className="w-full text-left font-mono text-xs">
              <thead>
                <tr className="border-b border-zinc-800/80 bg-zinc-950/60 text-zinc-500">
                  <th className="px-4 py-2 font-normal">{t.col_time}</th>
                  <th className="px-4 py-2 font-normal">{t.col_host}</th>
                  <th className="px-4 py-2 font-normal">{t.load}</th>
                  <th className="px-4 py-2 font-normal">{t.memory}</th>
                  <th className="px-4 py-2 font-normal">{t.disk}</th>
                  <th className="px-4 py-2 font-normal">{t.containers}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/60">
                {history
                  .slice(-10)
                  .reverse()
                  .map((row, idx) => (
                    <tr key={idx} className="hover:bg-zinc-900/40">
                      <td className="px-4 py-2 text-[11px] text-zinc-500">
                        {row.timestamp.replace('T', ' ').slice(0, 19)}
                      </td>
                      <td className="px-4 py-2 text-zinc-200">{row.host_id}</td>
                      <td className="px-4 py-2 text-zinc-300">{row.load_1m.toFixed(2)}</td>
                      <td className="px-4 py-2 text-zinc-300">{row.mem_percent.toFixed(1)}%</td>
                      <td className="px-4 py-2 text-zinc-300">{row.disk_percent.toFixed(0)}%</td>
                      <td className="px-4 py-2 text-zinc-400">{row.containers}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </section>
        )}
      </div>

      {/* Host Create / Edit Modal */}
      {showModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs">
          <form
            onSubmit={handleSave}
            className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-lg border border-zinc-800 bg-[#111113] p-5 shadow-2xl"
          >
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-zinc-100">
                {editingId ? `${t.edit_host} · ${editingId}` : t.add_host}
              </h2>
              <button type="button" onClick={() => setShowModal(false)} className="text-zinc-500 hover:text-zinc-200">
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-zinc-400">Host ID *</label>
                  <input
                    required
                    disabled={!!editingId}
                    value={form.host_id}
                    onChange={(e) => setForm({ ...form, host_id: e.target.value })}
                    placeholder="test-03"
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600 disabled:opacity-50"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-zinc-400">Hostname / IP *</label>
                  <input
                    required
                    value={form.hostname}
                    onChange={(e) => setForm({ ...form, hostname: e.target.value })}
                    placeholder="192.168.1.100"
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-zinc-400">SSH User *</label>
                  <input
                    required
                    value={form.user}
                    onChange={(e) => setForm({ ...form, user: e.target.value })}
                    placeholder="root"
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-zinc-400">SSH Port *</label>
                  <input
                    required
                    type="number"
                    min={1}
                    max={65535}
                    value={form.port}
                    onChange={(e) => setForm({ ...form, port: Number(e.target.value) || 22 })}
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-zinc-400">Description</label>
                <input
                  value={form.description}
                  onChange={(e) => setForm({ ...form, description: e.target.value })}
                  placeholder="Production / Staging / DB Server"
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-zinc-100 outline-none focus:border-zinc-600"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-zinc-400">SSH Password</label>
                  <input
                    type="password"
                    value={form.password}
                    onChange={(e) => setForm({ ...form, password: e.target.value })}
                    placeholder={editingId ? t.password_keep_hint : '••••••'}
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-zinc-400">Or Env Var (optional)</label>
                  <input
                    value={form.password_env}
                    onChange={(e) => setForm({ ...form, password_env: e.target.value })}
                    placeholder="SSH_PASSWORD_TEST03"
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-zinc-400">SSH Private Key Path (optional)</label>
                <input
                  value={form.key_path}
                  onChange={(e) => setForm({ ...form, key_path: e.target.value })}
                  placeholder="~/.ssh/id_rsa"
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-zinc-400">Allowed Log Dirs</label>
                  <input
                    value={form.allowed_log_dirs}
                    onChange={(e) => setForm({ ...form, allowed_log_dirs: e.target.value })}
                    placeholder="/var/log,/data/logs"
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-zinc-400">Allowed Services</label>
                  <input
                    value={form.allowed_services}
                    onChange={(e) => setForm({ ...form, allowed_services: e.target.value })}
                    placeholder="docker,nginx,mysql"
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                  />
                </div>
              </div>

              <div className="flex items-center gap-5 pt-1">
                <label className="flex cursor-pointer items-center gap-2 text-zinc-300">
                  <input
                    type="checkbox"
                    checked={form.enabled}
                    onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
                    className="rounded border-zinc-700 bg-zinc-900"
                  />
                  {t.enabled_label}
                </label>
                <label className="flex cursor-pointer items-center gap-2 text-zinc-300">
                  <input
                    type="checkbox"
                    checked={form.is_default}
                    onChange={(e) => setForm({ ...form, is_default: e.target.checked })}
                    className="rounded border-zinc-700 bg-zinc-900"
                  />
                  {t.set_default_host}
                </label>
              </div>
            </div>

            {testResult && !testResult.loading && (
              <div
                className={`mt-4 rounded-md border px-3 py-2 font-mono text-[11px] ${
                  testResult.ok
                    ? 'border-emerald-500/30 bg-emerald-950/20 text-emerald-400'
                    : 'border-rose-500/30 bg-rose-950/20 text-rose-300'
                }`}
              >
                {testResult.ok ? '● ' : '✕ '}
                {testResult.msg}
              </div>
            )}

            <div className="mt-5 flex items-center justify-between">
              <button
                type="button"
                disabled={testResult?.loading || !form.hostname.trim()}
                onClick={handleTestHost}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-200 transition hover:border-zinc-500 hover:bg-zinc-800 disabled:opacity-40"
              >
                {testResult?.loading && <Loader2 className="h-3 w-3 animate-spin" />}
                {testResult?.loading ? t.testing : t.test_conn}
              </button>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setShowModal(false)}
                  className="rounded-md border border-zinc-800 px-3 py-1.5 text-xs text-zinc-400 hover:text-zinc-200"
                >
                  {t.cancel}
                </button>
                <button
                  type="submit"
                  className="rounded-md bg-zinc-100 px-4 py-1.5 text-xs font-medium text-zinc-950 hover:bg-white"
                >
                  {t.save}
                </button>
              </div>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
