import * as Select from '@radix-ui/react-select'
import { Check, ChevronDown, Cpu, Server } from 'lucide-react'

interface Props {
  label: string
  value: string
  onChange: (value: string) => void
  options: { id: string; title: string; detail?: string }[]
  host?: boolean
}

export function Picker({ label, value, options, onChange, host }: Props) {
  const Icon = host ? Server : Cpu
  const current = options.find(o => o.id === value)
  return <Select.Root value={value} onValueChange={onChange} disabled={!options.length}>
    <Select.Trigger aria-label={label} title={current?.title} className={'picker ' + (host ? 'picker-host' : '')}>
      <Icon size={15} className="shrink-0 text-teal-300"/>
      <Select.Value placeholder={label}>{current?.title || label}</Select.Value>
      <Select.Icon asChild><ChevronDown size={15} className="ml-auto shrink-0 text-zinc-400"/></Select.Icon>
    </Select.Trigger>
    <Select.Portal>
      <Select.Content position="popper" align="start" sideOffset={6} collisionPadding={10} className="picker-menu">
        <Select.Viewport className="p-1">
          {options.map(o => <Select.Item key={o.id} value={o.id} textValue={o.title} className="picker-item">
            <Icon size={15} className="shrink-0"/>
            <div className="min-w-0 flex-1">
              <Select.ItemText>{o.title}</Select.ItemText>
              {o.detail && o.detail !== o.title && <div className="mt-0.5 truncate text-[11px] text-zinc-400">{o.detail}</div>}
            </div>
            <Select.ItemIndicator><Check size={15}/></Select.ItemIndicator>
          </Select.Item>)}
        </Select.Viewport>
      </Select.Content>
    </Select.Portal>
  </Select.Root>
}
