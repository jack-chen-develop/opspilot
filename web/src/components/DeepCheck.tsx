import { apiFetch as fetch } from '../auth'
import type { Completed, HardwareReport } from './HardwarePanel'
import { useRef, useState } from 'react'
import { Activity, Loader2 } from 'lucide-react'
import type { HostItem, Lang } from '../types'

type Result = {
  token?: string
  user: string
  hostname: string
  port: number
  command?: string
  packages: string[]
  nvidia: boolean
  reason?: string
  installed?: boolean
  remaining?: string[] | null
  exit_code?: number | null
  report?: HardwareReport
}

export function DeepCheck({ host, lang, onReport }: { host: HostItem; lang: Lang; onReport: (value: Completed) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [data, setData] = useState<Result>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const tr = (zh: string, en: string) => lang === 'zh' ? zh : en

  async function run(approved?: boolean) {
    if (busy) return
    const planning = approved === undefined
    const token = data?.token
    setError('')
    setData(undefined)
    setBusy(planning ? tr('正在检查组件…', 'Checking tools…') :
      approved ? tr('正在安装并复检，请勿重复操作…', 'Installing and checking again…') : tr('正在取消…', 'Cancelling…'))
    if (planning) dialog.current?.showModal()
    try {
      const response = await fetch('/api/hosts/' + encodeURIComponent(host.host_id) + '/deep/' + (planning ? 'plan' : 'decision'), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(planning ? {} : { token, approved }),
      })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || response.statusText)
      if (result.cancelled) dialog.current?.close()
      else {
        setData(result)
        if (result.report) onReport({ id: host.host_id, report: result.report, time: Date.now() })
      }
    } catch (err) {
      setError(String(err) + (approved ? tr(' 请先核实主机状态，不要重复安装。', ' Verify host state before retrying.') : ''))
    } finally {
      setBusy('')
    }
  }

  const button = 'rounded-md border border-zinc-700 px-3 py-1.5 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-40'
  return <>
    <button type="button" disabled={!host.enabled || !!busy} className={button + ' inline-flex items-center gap-1 whitespace-nowrap'} onClick={() => run()}>
      <Activity size={13} />{tr('深度检测', 'Deep check')}
    </button>
    <dialog ref={dialog} aria-label={tr('硬件深度检测', 'Hardware diagnostics')}
      onCancel={e => { e.preventDefault(); if (!busy) data?.token ? run(false) : dialog.current?.close() }}
      className="m-auto w-[min(92vw,34rem)] max-h-[85vh] space-y-4 overflow-auto rounded-xl border border-zinc-700 bg-zinc-950 p-6 text-sm leading-6 text-zinc-300 backdrop:bg-black/70">
      <h2 className="text-base font-semibold text-white">{tr('硬件深度检测', 'Hardware diagnostics')} · {host.host_id}</h2>
      {busy && <p className="flex items-center gap-2"><Loader2 size={16} className="animate-spin" />{busy}</p>}
      {error && <p role="alert" className="text-rose-300">{error}</p>}
      {data && <>
        <p className="break-all font-mono text-xs">{data.user}@{data.hostname}:{data.port}</p>
        {data.token && <>
          <p>{tr('将安装缺少的组件', 'Missing packages to install')} <strong className="text-white">{data.packages.join(', ')}</strong></p>
          <code className="block break-words rounded bg-zinc-900 p-3 text-xs text-amber-200">{data.command}</code>
          <p>{tr('使用系统软件源和管理员权限，可能同时安装依赖或启动服务。不会安装显卡驱动。确认在 3 分钟内有效，完成后自动复检。', 'Uses system repositories and admin privileges. Dependencies may be installed and services started. No GPU driver changes. Confirm within 3 minutes for automatic recheck.')}</p>
        </>}
        {data.reason && <p className="text-amber-300">{data.reason}</p>}
        {!data.nvidia && <p>{tr('未发现 nvidia-smi，仅尝试读取系统提供的 GPU 指标。', 'No nvidia-smi. Only kernel GPU metrics will be queried.')}</p>}
        {data.report && <>
          {data.installed === false ? <p className="text-amber-300">
            {tr('未能确认安装成功。请检查免密 sudo 权限、软件源及包管理器锁。', 'Install not verified. Check noninteractive sudo, repositories and package locks.')}
            {data.remaining?.length ? ' · ' + data.remaining.join(', ') : ''}
            {data.exit_code != null && ' · exit ' + data.exit_code}
          </p> : !data.reason && <p className="text-emerald-300">{data.installed ? tr('组件安装已验证', 'Installation verified') : tr('所需通用组件已就绪，无需安装', 'Required utilities already available')}</p>}
          {data.report.error ? <p className="text-rose-300">{data.report.error}</p> : <>
            <h3 className="font-medium text-white">{tr('检测结果', 'Diagnostic results')}</h3>
            {!data.report.findings?.length && <p>{tr('已采集指标未触发告警。', 'No alerts in available readings.')}</p>}
            {data.report.findings?.map(note => <p key={note} className="text-amber-300">{note}</p>)}
            {data.report.limitations?.map(note => <p key={note}>{note}</p>)}
            <details><summary className="cursor-pointer">{tr('查看指标明细', 'View readings')}</summary>
              <pre className="mt-2 overflow-auto rounded bg-zinc-900 p-3 text-xs">{JSON.stringify(data.report.snapshot, null, 2)}</pre>
            </details>
          </>}
        </>}
      </>}
      {!busy && <div className="flex justify-end gap-2">
        <button type="button" className={button} onClick={() => data?.token ? run(false) : dialog.current?.close()}>{data?.token ? tr('取消', 'Cancel') : tr('关闭', 'Close')}</button>
        {data?.token && <button type="button" className="rounded-md bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950" onClick={() => run(true)}>{tr('确认安装并复检', 'Install and recheck')}</button>}
      </div>}
    </dialog>
  </>
}
