export type Row = {kind:string; model:string; baseline:string; calls:number; prompt:number; completion:number; cached:number; missing:number}
type Rate = {input:number|null; output:number|null; cached:number|null}
export type Policy = {task_limit:number; day_limit:number; month_limit:number; rates:Record<string,Rate>; inspection:number|null; economy:string}
export function estimate(rows:Row[], {rates,inspection}:Policy) {
  const cost = (r:Row,k:string) => {
    const p = rates[k]
    if(p?.input == null || p.output == null) return null
    return ((r.prompt-r.cached)*p.input+r.cached*(p.cached??p.input)+r.completion*p.output)/1e6
  }
  let comparableSpend=0, spend=0, local=0, delta=0, unknown=0, tokens=0, known=false, compared=false
  const details = rows.map(r=>{
    const zero = r.kind==='local'
    const actual = zero ? 0 : cost(r,r.model)
    const base = zero ? (inspection==null ? null : inspection*r.calls) : cost(r,r.baseline)
    tokens+=r.prompt+r.completion
    if(zero) local+=r.calls
    if(actual!=null && r.calls>r.missing){ spend+=actual; known=true }
    if(base==null || actual==null) unknown+=r.calls
    else {
      unknown+=r.missing
      if(r.calls>r.missing && (zero||r.kind==='economy')) compared=true
      comparableSpend+=actual
      delta+=base-actual
    }
    return {r, zero, actual, base}
  })
  return {details, comparableSpend, spend, local, delta, unknown, tokens, known, compared}
}
