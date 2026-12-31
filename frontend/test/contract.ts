/** Checks a faked success reply against the matching operation in the backend's openapi.json. */
import Ajv from 'ajv'
import type { ValidateFunction } from 'ajv'
import document from '../../openapi.json'

type Operation = { responses: Record<string, { content?: { 'application/json'?: { schema?: object } } }> }
const spec = document as unknown as { paths: Record<string, Record<string, Operation>>; components: object }
const ajv = new Ajv({ format: false })
const compiled = new Map<object, ValidateFunction>()
const params = (template: string) => template.split('{').length
// A literal address wins over a template that also matches it.
const templates = Object.keys(spec.paths).sort((a, b) => params(a) - params(b))
  .map(template => [new RegExp(`^${template.replace(/\{[^}]+\}/g, '[^/]+')}$`), spec.paths[template]] as const)

/** What is wrong with the reply, or nothing. Operations declared without a response model accept anything. */
export function mismatch(method: string, pathname: string, status: number, body: unknown): string | undefined {
  const operation = templates.find(([pattern, item]) => pattern.test(pathname) && item[method.toLowerCase()])?.[1][method.toLowerCase()]
  if (!operation) return `${method} ${pathname}: the backend has no such operation`
  const declared = operation.responses[status] ?? Object.entries(operation.responses).find(([code]) => code.startsWith('2'))?.[1]
  const schema = declared?.content?.['application/json']?.schema
  if (!schema || !Object.keys(schema).length) return
  let validate = compiled.get(schema)
  if (!validate) compiled.set(schema, validate = ajv.compile({ ...schema, components: spec.components }))
  if (!validate(body)) return `${method} ${pathname} ${status}: ${ajv.errorsText(validate.errors, { dataVar: 'reply' })}`
}
