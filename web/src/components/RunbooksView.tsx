import { useState } from 'react'
import { Plus, Search, Trash2, X } from 'lucide-react'
import { useT } from '../i18n'
import type { Lang, RunbookItem } from '../types'

interface Props {
  lang: Lang
  items: RunbookItem[]
  onCreate: (data: Omit<RunbookItem, 'id' | 'updated_at'>) => Promise<void>
  onDelete: (id: string) => Promise<void>
}

export function RunbooksView({ lang, items, onCreate, onDelete }: Props) {
  const t = useT(lang)
  const [query, setQuery] = useState('')
  const [showModal, setShowModal] = useState(false)
  const [form, setForm] = useState({
    title: '',
    host: 'all',
    symptoms: '',
    root_cause: '',
    solution: '',
  })

  const filtered = items.filter((r) => {
    const q = query.toLowerCase()
    return (
      r.title.toLowerCase().includes(q) ||
      r.symptoms.toLowerCase().includes(q) ||
      r.root_cause.toLowerCase().includes(q) ||
      r.solution.toLowerCase().includes(q)
    )
  })

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.title.trim()) return
    await onCreate(form)
    setForm({ title: '', host: 'all', symptoms: '', root_cause: '', solution: '' })
    setShowModal(false)
  }

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <header className="flex items-center justify-between border-b border-zinc-800/80 px-6 py-4">
        <div>
          <h1 className="text-sm font-semibold tracking-tight text-zinc-100">{t.runbooks_title}</h1>
          <p className="mt-0.5 text-xs text-zinc-500">{t.runbooks_sub}</p>
        </div>
        <div className="flex items-center gap-2.5">
          <div className="relative">
            <Search className="absolute top-2 left-2.5 h-3.5 w-3.5 text-zinc-600" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t.runbooks_search}
              className="w-52 rounded-md border border-zinc-800 bg-zinc-950 py-1.5 pr-3 pl-8 text-xs text-zinc-200 placeholder-zinc-600 outline-none focus:border-zinc-600"
            />
          </div>
          <button
            onClick={() => setShowModal(true)}
            className="inline-flex items-center gap-1.5 rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition hover:bg-white"
          >
            <Plus className="h-3.5 w-3.5" />
            {t.add_runbook}
          </button>
        </div>
      </header>

      <div className="flex-1 overflow-y-auto p-6">
        {filtered.length === 0 ? (
          <div className="flex h-52 items-center justify-center rounded-lg border border-dashed border-zinc-800 text-xs text-zinc-600">
            {t.no_runbooks}
          </div>
        ) : (
          <div className="space-y-3">
            {filtered.map((item) => (
              <div key={item.id} className="rounded-lg border border-zinc-800 bg-[#111113] p-5">
                <div className="flex items-start justify-between gap-4">
                  <div className="flex items-center gap-2.5">
                    <span className="rounded border border-zinc-700 bg-zinc-900 px-1.5 py-0.5 font-mono text-[11px] text-zinc-300">
                      {item.id}
                    </span>
                    <h3 className="text-sm font-medium text-zinc-100">{item.title}</h3>
                    <span className="font-mono text-[11px] text-zinc-500">@{item.host}</span>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="font-mono text-[11px] text-zinc-600">{item.updated_at}</span>
                    <button
                      onClick={() => onDelete(item.id)}
                      className="rounded p-1 text-zinc-600 transition hover:text-rose-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
                <div className="mt-3.5 grid grid-cols-1 gap-3 text-xs md:grid-cols-3">
                  <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-3">
                    <div className="mb-1 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                      {t.symptoms}
                    </div>
                    <p className="leading-relaxed text-zinc-300">{item.symptoms}</p>
                  </div>
                  <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-3">
                    <div className="mb-1 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                      {t.root_cause}
                    </div>
                    <p className="leading-relaxed text-zinc-300">{item.root_cause}</p>
                  </div>
                  <div className="rounded-md border border-zinc-800/80 bg-[#0c0c0e] p-3">
                    <div className="mb-1 font-mono text-[10px] uppercase tracking-wider text-zinc-500">
                      {t.solution}
                    </div>
                    <p className="leading-relaxed text-zinc-300">{item.solution}</p>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {showModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs">
          <form
            onSubmit={handleSubmit}
            className="w-full max-w-md rounded-lg border border-zinc-800 bg-[#111113] p-5 shadow-2xl"
          >
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-zinc-100">{t.add_runbook}</h2>
              <button type="button" onClick={() => setShowModal(false)} className="text-zinc-500 hover:text-zinc-200">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <input
                required
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
                placeholder="Title *"
                className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-zinc-100 outline-none focus:border-zinc-600"
              />
              <input
                value={form.host}
                onChange={(e) => setForm({ ...form, host: e.target.value })}
                placeholder="Host (all / test-01)"
                className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-zinc-100 outline-none focus:border-zinc-600"
              />
              <textarea
                required
                rows={2}
                value={form.symptoms}
                onChange={(e) => setForm({ ...form, symptoms: e.target.value })}
                placeholder={`${t.symptoms} *`}
                className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-zinc-100 outline-none focus:border-zinc-600"
              />
              <textarea
                required
                rows={2}
                value={form.root_cause}
                onChange={(e) => setForm({ ...form, root_cause: e.target.value })}
                placeholder={`${t.root_cause} *`}
                className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-zinc-100 outline-none focus:border-zinc-600"
              />
              <textarea
                required
                rows={2}
                value={form.solution}
                onChange={(e) => setForm({ ...form, solution: e.target.value })}
                placeholder={`${t.solution} *`}
                className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-3 py-2 text-zinc-100 outline-none focus:border-zinc-600"
              />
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
