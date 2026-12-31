import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { GroupEditor, TribeEditor } from './management-sections'

describe('community grouping selections', () => {
  it('preserves selected stable community IDs when titles collide', () => {
    const html = renderToStaticMarkup(<GroupEditor
      row={{ id: 'synthetic-group', name: 'Synthetic campus', kind: 'campus', community_ids: ['synthetic-two'] }}
      communities={[{ id: 'synthetic-one', title: 'Same title' }, { id: 'synthetic-two', title: 'Same title' }]}
      busy={false} save={vi.fn()}
    />)
    const inputs = html.match(/<input[^>]*>/g) || []
    expect(inputs.find((input) => input.includes('value="synthetic-one"'))).toEqual(expect.stringContaining('name="community_ids"'))
    expect(inputs.find((input) => input.includes('value="synthetic-one"'))).not.toContain('checked=""')
    expect(inputs.find((input) => input.includes('value="synthetic-two"'))).toEqual(expect.stringContaining('name="community_ids"'))
    expect(inputs.find((input) => input.includes('value="synthetic-two"'))).toContain('checked=""')
    expect(html).toMatch(/<option[^>]*value="campus"[^>]*selected=""[^>]*>campus<\/option>|<option[^>]*selected=""[^>]*value="campus"[^>]*>campus<\/option>/)
  })
})

describe('community grouping names', () => {
  it('labels one name field for every interface language', () => {
    const html = renderToStaticMarkup(<GroupEditor communities={[]} busy={false} save={vi.fn()} />)
    for (const [field, label] of [['en', 'English'], ['ru', 'Russian'], ['uz', 'Uzbek'], ['uz_new', 'Uzbek, new alphabet'], ['tg', 'Tajik']]) {
      expect(html).toContain(`<label>Name (${label})<input maxLength="100" name="name_${field}"/></label>`)
    }
  })
})

describe('tribe artwork isolation', () => {
  it('renders SVG through an image URL, never as active page markup', () => {
    const svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert("synthetic")</script><path d="M0 0" /></svg>'
    const html = renderToStaticMarkup(<TribeEditor
      row={{ campus: 'Synthetic campus', tribe: 'Synthetic tribe', color: '#123456', svg }}
      campuses={['Synthetic campus']} busy={false} save={vi.fn()}
    />)
    expect(html).toContain('src="data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg) + '"')
    expect(html).toContain('alt="Synthetic tribe artwork"')
    expect(html).not.toContain('<svg')
    expect(html).not.toContain('<script>')
    expect(html).toContain('&lt;svg')
  })
})
