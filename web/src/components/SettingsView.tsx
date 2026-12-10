import { useState } from 'react'
import { Check, Loader2, Pencil, Plus, Trash2, X } from 'lucide-react'
import { useT } from '../i18n'
import type { Lang, ProviderItem, ProvidersResponse } from '../types'

interface Props {
  lang: Lang
  data: ProvidersResponse | null
  onRefresh: () => Promise<void>
  onPrefsChange: (prefs: {
    active_provider?: string
    compact_provider?: string
    auto_compact_enabled?: boolean
    auto_compact_threshold?: number
  }) => Promise<void>
}

export function SettingsView({ lang, data, onRefresh, onPrefsChange }: Props) {
  const t = useT(lang)
  const [showModal, setShowModal] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [testState, setTestState] = useState<Record<string, { loading?: boolean; ok?: boolean; msg?: string }>>({})
  const [form, setForm] = useState({
    id: '',
    name: '',
    base_url: '',
    api_key: '',
    api_key_env: '',
    model: '',
  })

  const openCreate = () => {
    setEditingId(null)
    setForm({ id: '', name: '', base_url: 'https://api.deepseek.com/v1', api_key: '', api_key_env: '', model: 'deepseek-chat' })
    setShowModal(true)
  }

  const openEdit = (p: ProviderItem) => {
    setEditingId(p.id)
    setForm({
      id: p.id,
      name: p.name,
      base_url: p.base_url,
      api_key: '',
      api_key_env: p.api_key_env,
      model: p.model,
    })
    setShowModal(true)
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    await fetch('/api/providers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(form),
    })
    setShowModal(false)
    await onRefresh()
  }

  const handleDelete = async (id: string) => {
    await fetch(`/api/providers/${encodeURIComponent(id)}`, { method: 'DELETE' })
    await onRefresh()
  }

  const handleTest = async (id: string) => {
    setTestState((prev) => ({ ...prev, [id]: { loading: true } }))
    try {
      const r = await fetch(`/api/providers/${encodeURIComponent(id)}/test`, { method: 'POST' })
      const res = await r.json()
      setTestState((prev) => ({
        ...prev,
        [id]: {
          loading: false,
          ok: res.ok,
          msg: res.ok ? `OK (${res.latency_ms}ms)` : res.error || 'Failed',
        },
      }))
    } catch (e) {
      setTestState((prev) => ({ ...prev, [id]: { loading: false, ok: false, msg: String(e) } }))
    }
  }

  const items = data?.items || []

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <header className="flex items-center justify-between border-b border-zinc-800/80 px-6 py-4">
        <div>
          <h1 className="text-sm font-semibold tracking-tight text-zinc-100">{t.settings_title}</h1>
          <p className="mt-0.5 text-xs text-zinc-500">{t.settings_sub}</p>
        </div>
        <button
          onClick={openCreate}
          className="inline-flex items-center gap-1.5 rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white"
        >
          <Plus className="h-3.5 w-3.5" />
          {t.add_provider}
        </button>
      </header>

      <div className="flex-1 space-y-6 overflow-y-auto p-6">
        {/* Context Compaction Policy Card */}
        {data && (
          <section className="rounded-lg border border-zinc-800 bg-[#111113] p-5">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-zinc-400">{t.active_model}</label>
                <select
                  value={data.active_provider}
                  onChange={(e) => onPrefsChange({ active_provider: e.target.value })}
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs text-zinc-100 outline-none focus:border-zinc-600"
                >
                  {items.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.model})
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-zinc-400">{t.compact_model}</label>
                <select
                  value={data.compact_provider || data.active_provider}
                  onChange={(e) => onPrefsChange({ compact_provider: e.target.value })}
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs text-zinc-100 outline-none focus:border-zinc-600"
                >
                  {items.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.model})
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex items-end justify-between gap-3">
                <div className="flex-1">
                  <label className="mb-1.5 block text-xs font-medium text-zinc-400">{t.threshold_label}</label>
                  <input
                    type="number"
                    min={6}
                    max={60}
                    value={data.auto_compact_threshold}
                    onChange={(e) => onPrefsChange({ auto_compact_threshold: Number(e.target.value) || 14 })}
                    className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-xs text-zinc-100 outline-none focus:border-zinc-600"
                  />
                </div>
                <label className="flex cursor-pointer items-center gap-2 pb-2 text-xs text-zinc-300">
                  <input
                    type="checkbox"
                    checked={data.auto_compact_enabled}
                    onChange={(e) => onPrefsChange({ auto_compact_enabled: e.target.checked })}
                    className="rounded border-zinc-700 bg-zinc-900"
                  />
                  {t.auto_compact}
                </label>
              </div>
            </div>
          </section>
        )}

        {/* Providers Table */}
        <section className="overflow-hidden rounded-lg border border-zinc-800 bg-[#111113]">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-800 bg-zinc-950/60 text-zinc-500">
                <th className="px-4 py-2.5 font-medium">Provider</th>
                <th className="px-4 py-2.5 font-medium">Model</th>
                <th className="px-4 py-2.5 font-medium">Base URL</th>
                <th className="px-4 py-2.5 font-medium">API Key</th>
                <th className="px-4 py-2.5 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70">
              {items.map((p) => {
                const isActive = data?.active_provider === p.id
                const st = testState[p.id]
                return (
                  <tr key={p.id} className="hover:bg-zinc-900/50">
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-zinc-100">{p.name}</span>
                        {isActive && (
                          <span className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-400">
                            <Check className="h-2.5 w-2.5" /> active
                          </span>
                        )}
                      </div>
                      <div className="font-mono text-[11px] text-zinc-500">{p.id}</div>
                    </td>
                    <td className="px-4 py-3 font-mono text-zinc-200">{p.model}</td>
                    <td className="max-w-xs truncate px-4 py-3 font-mono text-[11px] text-zinc-400">
                      {p.base_url}
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px] text-zinc-400">
                      {p.masked_api_key || (p.api_key_env ? `env:${p.api_key_env}` : '—')}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-2">
                        {st && !st.loading && (
                          <span className={`font-mono text-[11px] ${st.ok ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {st.msg}
                          </span>
                        )}
                        <button
                          onClick={() => handleTest(p.id)}
                          disabled={st?.loading}
                          className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:text-zinc-100"
                        >
                          {st?.loading && <Loader2 className="h-3 w-3 animate-spin" />}
                          {st?.loading ? t.testing : t.test_conn}
                        </button>
                        <button
                          onClick={() => openEdit(p)}
                          className="rounded border border-zinc-800 p-1 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                          title={t.edit}
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        {items.length > 1 && (
                          <button
                            onClick={() => handleDelete(p.id)}
                            className="rounded border border-zinc-800 p-1 text-zinc-500 hover:border-rose-500/40 hover:text-rose-400"
                            title={t.delete}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </section>
      </div>

      {showModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs">
          <form
            onSubmit={handleSave}
            className="w-full max-w-md rounded-lg border border-zinc-800 bg-[#111113] p-5 shadow-2xl"
          >
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-zinc-100">
                {editingId ? `${t.edit} · ${editingId}` : t.add_provider}
              </h2>
              <button type="button" onClick={() => setShowModal(false)} className="text-zinc-500 hover:text-zinc-200">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="mb-1 block text-zinc-400">ID *</label>
                <input
                  required
                  disabled={!!editingId}
                  value={form.id}
                  onChange={(e) => setForm({ ...form, id: e.target.value })}
                  placeholder="deepseek / qwen / ollama"
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600 disabled:opacity-50"
                />
              </div>
              <div>
                <label className="mb-1 block text-zinc-400">Display Name *</label>
                <input
                  required
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="DeepSeek Chat"
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-zinc-100 outline-none focus:border-zinc-600"
                />
              </div>
              <div>
                <label className="mb-1 block text-zinc-400">Base URL *</label>
                <input
                  required
                  value={form.base_url}
                  onChange={(e) => setForm({ ...form, base_url: e.target.value })}
                  placeholder="https://api.deepseek.com/v1"
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                />
              </div>
              <div>
                <label className="mb-1 block text-zinc-400">Model Name *</label>
                <input
                  required
                  value={form.model}
                  onChange={(e) => setForm({ ...form, model: e.target.value })}
                  placeholder="deepseek-chat / glm-5.4 / qwen-plus"
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                />
              </div>
              <div>
                <label className="mb-1 block text-zinc-400">API Key</label>
                <input
                  type="password"
                  value={form.api_key}
                  onChange={(e) => setForm({ ...form, api_key: e.target.value })}
                  placeholder={editingId ? t.api_key_placeholder : 'sk-...'}
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                />
              </div>
              <div>
                <label className="mb-1 block text-zinc-400">Or Env Var Name (optional)</label>
                <input
                  value={form.api_key_env}
                  onChange={(e) => setForm({ ...form, api_key_env: e.target.value })}
                  placeholder="OPENAI_API_KEY"
                  className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
                />
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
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
          </form>
        </div>
      )}
    </div>
  )
}
