import { useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { useT } from '../i18n'
import type { AuditItem, Lang } from '../types'

interface Props {
  lang: Lang
  items: AuditItem[]
  onRefresh: () => void
}

export function AuditView({ lang, items, onRefresh }: Props) {
  const t = useT(lang)
  const [onlySensitive, setOnlySensitive] = useState(false)
  const filtered = onlySensitive ? items.filter((i) => i.sensitive) : items

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <header className="flex items-center justify-between border-b border-zinc-800/80 px-6 py-4">
        <div>
          <h1 className="text-sm font-semibold tracking-tight text-zinc-100">{t.audit_title}</h1>
          <p className="mt-0.5 text-xs text-zinc-500">{t.audit_sub}</p>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex cursor-pointer items-center gap-2 text-xs text-zinc-400">
            <input
              type="checkbox"
              checked={onlySensitive}
              onChange={(e) => setOnlySensitive(e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-900"
            />
            {t.only_sensitive}
          </label>
          <button
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 rounded-md border border-zinc-800 bg-[#111113] px-3 py-1.5 text-xs text-zinc-300 hover:border-zinc-700 hover:text-zinc-100"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {t.refresh}
          </button>
        </div>
      </header>

      <div className="flex-1 overflow-y-auto p-6">
        <div className="overflow-hidden rounded-lg border border-zinc-800 bg-[#111113]">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-800 bg-zinc-950/60 text-zinc-500">
                <th className="px-4 py-2.5 font-medium">{t.col_time}</th>
                <th className="px-4 py-2.5 font-medium">{t.col_host}</th>
                <th className="px-4 py-2.5 font-medium">{t.col_tool}</th>
                <th className="px-4 py-2.5 font-medium">{t.col_args}</th>
                <th className="px-4 py-2.5 font-medium">{t.col_status}</th>
                <th className="px-4 py-2.5 text-right font-medium">{t.col_latency}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/60">
              {filtered.map((rec, idx) => (
                <tr key={idx} className="hover:bg-zinc-900/40">
                  <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-zinc-500">
                    {rec.timestamp.replace('T', ' ').slice(0, 19)}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-zinc-300">{rec.host}</td>
                  <td className="px-4 py-2.5 font-mono font-medium text-zinc-200">{rec.tool}</td>
                  <td className="max-w-xs truncate px-4 py-2.5 font-mono text-[11px] text-zinc-500">
                    {JSON.stringify(rec.args)}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-[11px]">
                    {rec.approved ? (
                      <span className={rec.sensitive ? 'text-amber-400' : 'text-emerald-400'}>
                        ● {rec.sensitive ? t.status_approved : t.status_readonly}
                      </span>
                    ) : (
                      <span className="text-rose-400">● {t.status_rejected}</span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-right font-mono text-zinc-500">
                    {rec.duration_ms}ms
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
