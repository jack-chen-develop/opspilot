import { apiFetch as fetch } from '../auth'
import { Picker } from './Picker'
import { useEffect, useState, useRef } from 'react'
import { Activity, Eye, Info, Cpu, HardDrive, RefreshCw, Zap } from 'lucide-react'
import type { HostItem, Lang } from '../types'

type Reading = number | null | undefined
type Disk = { device?: string; size_gib?: Reading; passed?: boolean | null; critical_warning?: Reading; used_pct?: Reading; media_errors?: Reading; temp_c?: Reading; skipped?: number }
type GPU = { index?: number; card?: string; temp_c?: Reading; util_pct?: Reading; used_mib?: Reading; total_mib?: Reading; watts?: Reading }
export type HardwareReport = {
  error?: string; findings?: string[]; limitations?: string[]
  snapshot?: { cpu: { peak_c?: Reading; samples?: number }; system: { cpu_busy_pct?: Reading; iowait_pct?: Reading }; disks: Disk[]; gpu: GPU[] }
}
export type Completed = { id: string; report: HardwareReport; time: number }

const fmt = (v: Reading, unit: string) => v == null ? '—' : Number(v.toFixed(1)) + unit
function Bar({ value, hot }: { value: Reading; hot?: boolean }) {
  return <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-zinc-800">
    {value != null && <div className={'h-full rounded-full transition-all ' + (hot ? 'bg-amber-400' : 'bg-teal-400')}
      style={{ width: Math.max(0, Math.min(100, value)) + '%' }} />}
  </div>
}

function Readings({ data, lang }: { data: HardwareReport; lang: Lang }) {
  const tr = (zh: string, en: string) => lang === 'zh' ? zh : en
  if (!data.snapshot) return <p className="hardware-error">{data.error || tr('未收到读数', 'No readings')}</p>
  const { cpu, system, disks, gpu } = data.snapshot
  const heading = 'flex items-center gap-2 text-xs font-medium text-zinc-400'
  const value = 'mt-2 font-mono text-2xl tracking-tight text-zinc-100'
  const rows = disks.filter(d => d.device)
  const skipped = disks.find(d => d.skipped)?.skipped
  const hot = (cpu.peak_c ?? 0) >= 85
  return <>
    <div className="grid gap-px bg-zinc-800 sm:grid-cols-2 xl:grid-cols-[1fr_1.4fr_1.5fr]">
      <div className="bg-[#111113] p-5">
        <h4 className={heading}><Cpu size={15}/>{tr('CPU 峰值温度', 'Peak CPU temperature')}</h4>
        <div className="my-3 flex items-center gap-4">
          <svg width="86" height="86" viewBox="0 0 100 100" aria-hidden="true">
            <circle cx="50" cy="50" r="42" fill="none" stroke="#29292d" strokeWidth="8" strokeDasharray="198 264" transform="rotate(135 50 50)"/>
            <circle opacity={cpu.peak_c == null ? 0 : 1} cx="50" cy="50" r="42" fill="none" stroke={hot ? '#fbbf24' : '#2dd4bf'} strokeWidth="8" strokeLinecap="round"
              strokeDasharray={Math.min(100,cpu.peak_c ?? 0)*1.98 + ' 264'} transform="rotate(135 50 50)"/>
            <text x="50" y="56" fill="#fafafa" fontSize="22" textAnchor="middle">{fmt(cpu.peak_c,'')}</text>
            <text x="50" y="85" fill="#a1a1aa" fontSize="12" textAnchor="middle">°C</text>
          </svg>
          <div className="space-y-2 text-xs text-zinc-400">
            <p>CPU <b className="font-mono text-zinc-100">{fmt(system.cpu_busy_pct,'%')}</b></p>
            <p>I/O wait <b className="font-mono text-zinc-100">{fmt(system.iowait_pct,'%')}</b></p>
          </div>
        </div>
        <div className="text-xs text-zinc-400">{cpu.samples ? cpu.samples + tr(' 个温度读数 · 85°C 提醒',' readings · alert at 85°C') : tr('未读到温度传感器','Sensor unavailable')}</div>
      </div>
      <div className="bg-[#111113] p-5">
        <h4 className={heading}><HardDrive size={15}/>{tr('硬盘健康','Disk health')} · SMART</h4>
        {!rows.length && <p className="mt-5 text-xs text-zinc-400">{tr('无可读取的磁盘','No readable drives')}</p>}
        {rows.map(d => {
          const failed = d.passed === false || !!d.critical_warning
          const warn = !!d.media_errors || (d.used_pct ?? 0) >= 90
          return <div key={d.device} className="mt-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-1">
              <span className="font-mono text-sm text-zinc-100">{d.device}</span>
              <span className={'health-tag ' + (failed ? 'text-rose-300' : warn ? 'text-amber-300' : d.passed ? 'text-teal-300' : 'text-zinc-400')}>
                {failed ? tr('异常','Failed') : warn ? tr('需关注','Review') : d.passed ? tr('通过','Passed') : tr('未验证','Unknown')}
              </span>
            </div>
            <p className="mt-1 font-mono text-zinc-400">{fmt(d.size_gib,' GiB')}{d.temp_c != null && ' · ' + fmt(d.temp_c,'°C')}</p>
            {d.used_pct != null && <><p className="mt-2 text-zinc-400">{tr('寿命已用 ','Endurance used ')}{d.used_pct}%</p><Bar value={d.used_pct} hot={warn}/></>}
          </div>
        })}
        {!!skipped && <p className="text-xs text-amber-300">{tr('跳过设备数 ','Skipped ')}{skipped}</p>}
      </div>
      <div className="bg-[#111113] p-5 sm:col-span-2 xl:col-span-1">
        <h4 className={heading}><Zap size={15}/>{tr('GPU 占用与功耗','GPU utilization and power')}</h4>
        {gpu.map((g,i) => g.util_pct == null && g.watts == null && g.used_mib == null && g.temp_c == null ?
          <div key={i} className="mt-5 flex items-center gap-3 rounded-lg border border-dashed border-zinc-700/80 bg-zinc-950/40 p-4">
            <Zap size={20} className="shrink-0 text-zinc-500"/>
            <div><p className="text-sm text-zinc-300">{tr('暂无 GPU 指标','GPU readings unavailable')}</p>
            <p className="mt-1 text-xs leading-5 text-zinc-400">{g.card || 'GPU'} · {tr('驱动未提供占用率和功耗','No utilization or power data')}</p></div>
          </div> : <div key={i} className="mt-3">
          <div className="flex justify-between text-xs text-zinc-400"><span>{g.index != null ? 'GPU '+g.index : g.card || tr('无驱动读数','Unavailable')}</span><span>{fmt(g.temp_c,'°C')}</span></div>
          <div className="flex justify-between"><span className={value}>{fmt(g.util_pct,'%')}</span><span className={value}>{fmt(g.watts,' W')}</span></div>
          <Bar value={g.util_pct}/>
          <p className="mt-3 text-xs text-zinc-400">{tr('显存 ','VRAM ')}{fmt(g.used_mib,'')} / {fmt(g.total_mib,' MiB')}</p>
          {!!g.total_mib && g.used_mib != null && <Bar value={100*g.used_mib/g.total_mib} hot={g.used_mib >= .95*g.total_mib}/>}
        </div>)}
      </div>
    </div>
    {!!(data.findings?.length || data.limitations?.length) && <div className="space-y-1 border-t border-zinc-800 px-5 py-3 text-xs leading-5">
      {data.findings?.map(n => <p className="text-amber-300" key={n}>{n}</p>)}
      {!!data.limitations?.length && <details className="text-zinc-400">
        <summary className="flex w-fit cursor-pointer items-center gap-2 hover:text-zinc-100">
          <Info size={14}/>{tr('部分指标不可用','Partial readings')} · {data.limitations.length} {tr('项说明','details')}
          <span className="text-teal-300">{tr('查看原因','Details')}</span>
        </summary>
        <ul className="mt-2 list-disc space-y-1 pl-5">{data.limitations.map(n => <li key={n}>{n}</li>)}</ul>
      </details>}
    </div>}
  </>
}

export function HardwarePanel({ hosts, lang, completed }: { hosts: HostItem[]; lang: Lang; completed?: Completed }) {
  const tr = (zh: string, en: string) => lang === 'zh' ? zh : en
  const preview = useRef<HTMLDialogElement>(null)
  const enabled = hosts.filter(h => h.enabled)
  const [choice, setChoice] = useState('')
  const [auto, setAuto] = useState(false)
  const [tick, refresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Completed>()
  const host = enabled.find(h => h.host_id === choice) || enabled.find(h => h.is_default) || enabled[0]
  const id = host?.host_id
  const identity = JSON.stringify([id, host?.hostname, host?.port, host?.user])
  useEffect(() => {
    if (completed) setChoice(completed.id)
  }, [completed])
  useEffect(() => {
    if (!id) return
    const controller = new AbortController()
    setBusy(true)
    const timer = setTimeout(async () => {
      try {
        const res = await fetch('/api/hosts/' + encodeURIComponent(id) + '/hardware', { method:'POST', signal: controller.signal })
        const report = await res.json()
        if (!controller.signal.aborted) setResult({ id, report: res.ok ? report : { error: report.detail }, time: Date.now() })
      } catch {
        if (!controller.signal.aborted) setResult({ id, report: { error: '连接失败 / Connection failed' }, time: Date.now() })
      } finally {
        if (!controller.signal.aborted) setBusy(false)
      }
    }, 150)
    return () => { clearTimeout(timer); controller.abort() }
  }, [identity, id, tick])
  useEffect(() => {
    if (!auto || busy || !id) return
    const timer = setInterval(() => { if (!document.hidden) refresh(n => n+1) }, 60000)
    return () => clearInterval(timer)
  }, [auto,busy,id])
  if (!host) return null
  const current = completed?.id === id && (result?.id !== id || completed.time > result.time) ? completed : result?.id === id ? result : undefined
  return <section className="hardware-shell overflow-hidden rounded-xl border border-zinc-800 bg-[#111113]">
    <div className="hardware-tools flex flex-wrap items-center gap-3 border-b border-zinc-800 px-5 py-3 text-xs text-zinc-400">
      <h3 className="mr-auto flex items-center gap-2 whitespace-nowrap text-[15px] font-semibold text-zinc-100"><Activity size={16} className="text-teal-400"/>{tr('硬件健康','Hardware health')}</h3>
      <button type="button" onClick={() => preview.current?.showModal()} className="sample-button"><Eye size={14}/>{tr('查看示例','View example')}</button>
      <dialog ref={preview} className="m-auto max-h-[90vh] w-[min(94vw,64rem)] overflow-auto rounded-xl border border-zinc-700 bg-zinc-950 text-zinc-100 backdrop:bg-black/75">
        <div className="flex items-center justify-between gap-4 p-5">
          <h3 className="text-sm font-medium text-amber-300">{tr('模拟数据 · 硬件健康面板示例','Example · simulated readings')}</h3>
          <button className="rounded bg-zinc-800 px-3 py-1.5 text-sm" onClick={() => preview.current?.close()}>{tr('关闭','Close')}</button>
        </div>
        <Readings lang={lang} data={{snapshot:{
          cpu:{peak_c:67.5,samples:16}, system:{cpu_busy_pct:62,iowait_pct:1.5},
          disks:[{device:'nvme0n1',size_gib:953.9,temp_c:42,passed:true,used_pct:17},
                 {device:'nvme1n1',size_gib:1863,temp_c:49,passed:true,used_pct:92}],
          gpu:[{index:0,temp_c:72,util_pct:84,watts:268.3,used_mib:18240,total_mib:24576}]
        },findings:[tr('nvme1n1 寿命已用 92%，建议检查备份并评估更换计划。','nvme1n1 has used 92% of estimated endurance. Check backups and plan replacement.')]}}/>
      </dialog>
      <Picker host label={tr('选择主机','Host')} value={id} onChange={setChoice}
        options={enabled.map(h => ({ id: h.host_id, title: h.host_id, detail: h.hostname }))} />
      <label className="flex cursor-pointer items-center gap-2 whitespace-nowrap"><input type="checkbox" className="accent-teal-400" checked={auto} onChange={e => setAuto(e.target.checked)}/>{tr('每分钟刷新','Every minute')}</label>
      <button type="button" className="refresh-button" disabled={busy} onClick={() => refresh(n => n+1)}>
        <RefreshCw size={13} className={busy ? 'animate-spin' : ''}/>{busy ? tr('采集中','Reading') : tr('刷新','Refresh')}
      </button>
    </div>
    {current ? <Readings data={current.report} lang={lang}/> : <p className="hardware-loading">{tr('正在读取硬件和系统指标…','Reading hardware and system metrics…')}</p>}
    <div className="flex flex-wrap justify-between gap-2 border-t border-zinc-800 px-5 py-2.5 text-xs text-zinc-400">
      <span>{tr('— 表示无读数 · SMART 查询可能唤醒休眠盘','— unavailable · SMART may wake sleeping disks')}</span>
      {current && <time>{new Date(current.time).toLocaleTimeString()}</time>}
    </div>
  </section>
}
