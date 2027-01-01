import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import './device-view.css'

/** A view of 21ID Screen: the subset of Adaptive Cards 1.5 in `device_views.schema.json`. The server has checked it. */
export type ViewNode = { type: string; [key: string]: unknown }
export type Card = ViewNode & { body: ViewNode[]; actions?: ViewNode[]; verticalContentAlignment?: string; '21id'?: { accent?: string; mode?: string } }
export type Act = (event: string, values: Record<string, string | number | boolean>) => void
type Values = Record<string, string>
type Context = { values: Values; set: (id: string, value: string) => void; run: (action: ViewNode) => void; load: (url: string) => Promise<string> }

const text = (node: ViewNode, key: string) => typeof node[key] === 'string' ? node[key] as string : undefined
const list = (node: ViewNode, key: string) => (node[key] ?? []) as ViewNode[]

function walk(nodes: ViewNode[], found: ViewNode[] = []): ViewNode[] {
  for (const node of nodes) {
    found.push(node)
    for (const key of ['items', 'columns']) walk(list(node, key), found)
  }
  return found
}

function initial(card: Card): Values {
  const values: Values = {}
  for (const node of walk(card.body)) {
    if (!node.type.startsWith('Input.')) continue
    const id = node.id as string
    if (node.type === 'Input.Number') values[id] = String(node.value ?? node.min)
    else if (node.type === 'Input.Toggle') values[id] = text(node, 'value') ?? 'false'
    else values[id] = text(node, 'value') ?? ''
  }
  return values
}

/** Give it a `key` that changes with the screen, so that a refresh keeps what was chosen. */
export function DeviceView({ card, act, load }: { card: Card; act: Act; load: (url: string) => Promise<string> }) {
  const [values, setValues] = useState(() => initial(card))
  const context: Context = {
    values, load,
    set: (id, value) => setValues(previous => ({ ...previous, [id]: value })),
    run: action => {
      const data = (action.data ?? {}) as Record<string, string | number | boolean>
      const merged = action.associatedInputs === 'none' ? data : { ...initial(card), ...values, ...data }
      act(text(action, 'verb') ?? 'submit', merged)
    },
  }
  const theme = card['21id'] ?? {}
  return <div className="dv" data-mode={theme.mode ?? 'dark'} data-accent={theme.accent ?? 'blue'} data-align={card.verticalContentAlignment ?? 'top'}>
    {card.body.map((node, index) => <Element key={index} node={node} context={context} />)}
    {card.actions && <Actions actions={card.actions} context={context} />}
  </div>
}

function Actions({ actions, context }: { actions: ViewNode[]; context: Context }) {
  return <div className="dv-actions">{actions.map((action, index) =>
    <button key={index} type="button" data-style={text(action, 'style') ?? 'default'} onClick={() => context.run(action)}>{text(action, 'title')}</button>)}</div>
}

function Box({ node, context, className, children, style }: { node: ViewNode; context: Context; className: string; children: ReactNode; style?: React.CSSProperties }) {
  const action = node.selectAction as ViewNode | undefined
  const props = {
    className: `${className} dv-space-${text(node, 'spacing') ?? 'default'}${node.separator ? ' dv-separator' : ''}`,
    'data-style': node.type === 'Container' || node.type === 'Column' || node.type === 'ColumnSet' ? text(node, 'style') ?? 'default' : 'default', style,
  }
  return action
    ? <div {...props} role="button" tabIndex={0} onClick={event => { event.stopPropagation(); context.run(action) }}
      onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); context.run(action) } }}>{children}</div>
    : <div {...props}>{children}</div>
}

function children(nodes: ViewNode[], context: Context) {
  return nodes.map((node, index) => <Element key={index} node={node} context={context} />)
}

function Element({ node, context }: { node: ViewNode; context: Context }) {
  const id = node.id as string
  const label = text(node, 'label')
  switch (node.type) {
    case 'TextBlock': return <Box node={node} context={context} className="dv-text">
      <p data-size={text(node, 'size') ?? 'default'} data-weight={text(node, 'weight') ?? 'default'} data-color={text(node, 'color') ?? 'default'}
        data-subtle={node.isSubtle ? '' : undefined} data-wrap={node.wrap ? '' : undefined}
        style={{ textAlign: (text(node, 'horizontalAlignment') ?? 'left') as 'left', ...(node.maxLines ? { WebkitLineClamp: node.maxLines as number, display: '-webkit-box', WebkitBoxOrient: 'vertical', overflow: 'hidden' } : {}) }}>{text(node, 'text')}</p>
    </Box>
    case 'Image': return <Box node={node} context={context} className={`dv-image dv-align-${text(node, 'horizontalAlignment') ?? 'left'}`}>
      <Picture url={text(node, 'url')!} alt={text(node, 'altText') ?? ''} size={text(node, 'size') ?? 'auto'} person={node.style === 'person'} load={context.load} />
    </Box>
    case 'Container': return <Box node={node} context={context} className="dv-container">{children(list(node, 'items'), context)}</Box>
    case 'ColumnSet': return <Box node={node} context={context} className="dv-columns">
      {list(node, 'columns').map((column, index) => {
        const width = column.width
        return <Box key={index} node={column} context={context} className={`dv-column dv-v-${text(column, 'verticalContentAlignment') ?? 'top'}`}
          style={{ flex: width === 'auto' ? '0 0 auto' : `${typeof width === 'number' ? width : 1} 1 0` }}>{children(list(column, 'items'), context)}</Box>
      })}
    </Box>
    case 'FactSet': return <Box node={node} context={context} className="dv-facts">
      <dl>{(node.facts as { title: string; value: string }[]).map((fact, index) => <div key={index}><dt>{fact.title}</dt><dd>{fact.value}</dd></div>)}</dl>
    </Box>
    case 'ActionSet': return <Box node={node} context={context} className="dv-actionset"><Actions actions={list(node, 'actions')} context={context} /></Box>
    case 'Input.ChoiceSet': {
      const choices = node.choices as { title: string; value: string }[]
      const chosen = context.values[id] ? context.values[id].split(',') : []
      const choose = (value: string) => context.set(id, node.isMultiSelect
        ? (chosen.includes(value) ? chosen.filter(item => item !== value) : [...chosen, value]).join(',')
        : value)
      return <Box node={node} context={context} className="dv-input">
        {label && <span>{label}</span>}
        <div className="dv-chips" role="group" aria-label={label}>{choices.map(choice =>
          <button key={choice.value} type="button" aria-pressed={chosen.includes(choice.value)} onClick={() => choose(choice.value)}>{choice.title}</button>)}</div>
      </Box>
    }
    case 'Input.Number': {
      const value = Number(context.values[id])
      const step = (by: number) => context.set(id, String(Math.min(node.max as number, Math.max(node.min as number, value + by))))
      return <Box node={node} context={context} className="dv-input">
        {label && <span>{label}</span>}
        <div className="dv-stepper"><button type="button" aria-label="−" onClick={() => step(-1)}>−</button><output>{value}</output><button type="button" aria-label="+" onClick={() => step(1)}>+</button></div>
      </Box>
    }
    case 'Input.Toggle': return <Box node={node} context={context} className="dv-input">
      {label && <span>{label}</span>}
      <label className="dv-toggle"><input type="checkbox" checked={context.values[id] === 'true'} onChange={event => context.set(id, String(event.target.checked))} />{text(node, 'title')}</label>
    </Box>
    default: return null
  }
}

function Picture({ url, alt, size, person, load }: { url: string; alt: string; size: string; person: boolean; load: (url: string) => Promise<string> }) {
  const [source, setSource] = useState('')
  useEffect(() => {
    let active = true
    let made = ''
    void load(url).then(value => { made = value; if (active) setSource(value); else URL.revokeObjectURL(value) }).catch(() => undefined)
    return () => { active = false; if (made) URL.revokeObjectURL(made) }
  }, [url, load])
  return <img src={source || undefined} alt={alt} data-size={size} data-person={person ? '' : undefined} />
}
