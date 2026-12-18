import { apiFetch as fetch } from './auth'
import { useEffect, useState } from 'react'
import { Picker } from './components/Picker'
import type { ProvidersResponse } from './types'

import { estimate, type Policy, type Row } from './estimate'
const money = (v:number) => v===0 ? "¥0.00" : '¥' + v.toFixed(6).replace(/0{1,4}$/, '')
const field = 'w-full min-w-0 rounded-md bg-zinc-900 border border-zinc-700 px-2 py-2 text-zinc-100'

export function Costs({providers,en}:{providers:ProvidersResponse;en:boolean}) {
  const t = (zh:string, english:string) => en ? english : zh
  const [rows,setRows] = useState<Row[]>([])
  const [policy,setPolicy] = useState<Policy>()
  const [note,setNote] = useState('')
  const [error,setError] = useState(false)
  async function refresh(){
    setError(false)
    try {
      const response = await fetch('/api/costs')
      if(!response.ok) throw Error()
      const data = await response.json()
      setRows(data.rows)
      setPolicy(data.policy)
      setNote('')
    } catch { setError(true) }
  }
  useEffect(()=>{void refresh()},[])
  if(error) return <button className="p-8" onClick={refresh}>{t('加载失败，点击重试','Load failed. Retry')}</button>
  if(!policy) return <div className="p-8">…</div>
  const {rates,economy,inspection} = policy
  const models = providers.items.map(p=>p.id+'/'+p.model)
  const main = models[providers.items.findIndex(p=>p.id===providers.active_provider)]
  const keys = [...new Set([...models,...rows.flatMap(r=>[r.model,r.baseline]).filter(Boolean)])]
  const {details:items, comparableSpend, spend, local, delta, unknown, tokens, known, compared}=estimate(rows,policy)
  const details = items.map(({r,zero,actual,base})=>{
    return <tr key={JSON.stringify([r.kind,r.model,r.baseline])} className="border-t border-zinc-800">
      <td className="py-3 pr-4">{zero?t('本地巡检','Local checks'):r.model}
        <div className="text-xs text-zinc-500">{r.kind}{r.kind==='economy'?' · vs '+r.baseline:''}</div></td>
      <td>{r.calls}</td><td>{(r.prompt+r.completion).toLocaleString()}</td>
      <td>{actual==null||r.missing===r.calls?'—':money(actual)}</td>
      <td>{base==null||actual==null||r.missing===r.calls?'—':money(base-actual)}</td></tr>
  })
  const update=(v:Partial<Policy>)=>{setPolicy({...policy,...v});setNote(t('预览 · 尚未保存','Preview · Unsaved'))}
  async function save(){
    try{
      const resp=await fetch('/api/costs',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(policy)})
      if(!resp.ok) throw Error()
      setNote(t('已保存','Saved'))
    }catch{setNote(t('保存失败，请补全输入、输出价格并检查模型密钥','Check both rates and the model key'))}
  }
  const cheap=rates[economy], primary=rates[main]
  const ready=cheap?.input!=null && cheap.output!=null && primary?.input!=null && primary.output!=null &&
    cheap.input<=primary.input && cheap.output<=primary.output && (cheap.input<primary.input||cheap.output<primary.output)
  return <div className="h-full overflow-auto text-sm tabular-nums"><div className="mx-auto max-w-5xl p-5 md:p-9 space-y-6">
    <header className="flex justify-between"><h1 className="text-xl font-semibold">{t('费用看板','Costs')}</h1>
      <button onClick={refresh}>{t('刷新数据','Refresh')}</button></header>
    <section className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-6">
      <div className="text-zinc-400">{t('累计预估节省 · 人民币','Estimated lifetime savings · CNY')}</div>
      <div className={'my-3 text-4xl font-semibold '+(delta<0?'text-amber-400':'text-emerald-400')}>{compared?money(delta):'—'}</div>
      {compared && comparableSpend+delta>0 && <><div className="flex h-2 overflow-hidden rounded bg-emerald-400">
        <div className="bg-zinc-500" style={{width:Math.min(100,100*comparableSpend/(comparableSpend+delta))+'%'}}/></div>
        <div className="mt-2 text-xs text-zinc-400">{t('可比基准','Comparable baseline')} {money(comparableSpend+delta)} · {t('节省','Saved')} {(100*delta/(comparableSpend+delta)).toFixed(1)}%</div></>}
      <div className="mt-6 grid gap-4 sm:grid-cols-3">{[[t('已计价费用','Estimated spend'),known?money(spend):'—'],[t('零 Token 巡检','Zero-token checks'),local],['Tokens',tokens.toLocaleString()]].map(([label,value])=><div key={label}><div className="text-zinc-400">{label}</div><strong className="text-lg">{value}</strong></div>)}</div>
    </section>
    {unknown>0 && <p className="text-amber-300">{unknown} {t('次缺少价格、基准或用量，未计入节省。','calls excluded from savings due to missing rates, baseline or usage.')}</p>}
    <div className="overflow-auto"><table className="w-full text-left whitespace-nowrap min-w-[520px]"><thead className="text-zinc-400"><tr>{[t('来源','Source'),t('次数','Calls'),'Tokens',t('估算费用','Cost'),t('估算节省','Savings')].map(x=><th className="pb-3 font-normal" key={x}>{x}</th>)}</tr></thead><tbody>{details}</tbody></table>
    {!rows.length&&<p className="py-4 text-zinc-400">{t('在对话中发送 /inspect 开始首次本地巡检。','Send /inspect in chat to start.')}</p>}</div>
    <h2 className="text-lg font-semibold">{t('模型路由与计价','Routing and rates')}</h2>
    <div className="grid gap-4 sm:grid-cols-2">
      <div className="min-w-0 [&_.picker]:h-[38px]">
        {t('经济模型','Economy model')}
        <Picker
          label={t('经济模型','Economy model')}
          value={economy || 'primary-only'}
          options={[
            { id: 'primary-only', title: t('仅主模型','Primary only') },
            ...providers.items.flatMap((p,i) => models[i] === main ? [] : [
              { id: models[i], title: p.model, detail: p.name }
            ])
          ]}
          onChange={id => update({economy: id === 'primary-only' ? '' : id})}
        />
      </div>
    <label>{t('原 AI 巡检平均费用（元 / 台次）','Previous AI cost per host check (CNY)')}<input className={field} type="number" min="0" step="any" value={inspection??''} onChange={e=>update({inspection:e.target.value===''?null:+e.target.value})}/></label></div>
    <p className="text-zinc-400">{t('启用后，简单只读查询和本轮结果会发送至经济模型。复杂任务仍用主模型。','Simple queries and their results go to the economy model. Complex tasks stay on primary.')}</p>
    {economy&&!ready&&<p className="text-amber-300">{t('路由未生效。请填全价格，经济模型输入和输出均不得更贵，至少一项更低。','Routing inactive. Enter both rates. Neither can be higher and one must be lower.')}</p>}
    <div className="grid grid-cols-[2fr_1fr_1fr_1fr] items-center gap-2">{[t('元 / 百万 Token','CNY / 1M'),t('输入','Input'),t('输出','Output'),t('缓存','Cached')].map(x=><span key={x}>{x}</span>)}
    {keys.map(k=><div className="contents" key={k}><span className="break-all">{k}{main===k?' ★':''}</span>{(['input','output','cached'] as const).map(f=><input key={f} aria-label={k+' '+f} className={field} type="number" min="0" step="any" value={rates[k]?.[f]??''} onChange={e=>{
      const next={...rates,[k]:{...rates[k],[f]:e.target.value===''?null:+e.target.value}}
      if(Object.values(next[k]).every(x=>x==null)) delete next[k]
      update({rates:next})
    }}/>)}</div>)}</div>
    <p className="text-xs leading-5 text-zinc-400">{t('从启用记录起，按当前单价重算。缓存留空按输入价。节省 = 成功巡检次数 × 原平均费用 + 经济模型用量按当时主模型计价的差额。仅供估算，不含外部 MCP 客户端费用。','Current prices apply to all recorded usage. Cached defaults to input. Savings combine successful local checks at your baseline and the same economy usage priced at the original primary rates. External MCP clients excluded.')}</p>
    <h2 className="text-lg font-semibold">{t('模型预算上限（元）','Model budgets (CNY)')}</h2>
    <div className="grid gap-4 sm:grid-cols-3">
      {(['task_limit','day_limit','month_limit'] as const).map((k,i)=>
        <label key={k}>{[t('每次任务','Per task'),t('每日','Daily'),t('每月','Monthly')][i]}
          <input className={field} type="number" min="0" step="any" value={policy[k]}
            onChange={e=>update({[k]:Number(e.target.value)})}/>
        </label>)}
    </div>
    <p className="text-xs text-zinc-400">{t('按输入字节和输出上限预留，返回用量后结算。缺少价格时暂停模型调用。零 Token 巡检不受影响。','Estimated usage is reserved before each call. Missing rates block model calls. Local checks remain available.')}</p>
    <button className="rounded-md bg-emerald-400 px-4 py-2 font-medium text-black" onClick={save}>{t('保存设置','Save settings')}</button> <span role="status">{note}</span>
  </div></div>
}
