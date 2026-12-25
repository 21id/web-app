export function FilterSelect({ label, all, value, options, onChange }: { label: string; all: string; value: string; options: { value: string; label: string }[]; onChange: (value: string) => void }) {
  // A filter from a shared link stays selectable even before (or without) its options.
  const listed = !value || options.some(option => option.value === value)
  return <label><span>{label}</span><select value={value} onChange={event => onChange(event.target.value)}>
    <option value="">{all}</option>
    {!listed && <option value={value}>{value}</option>}
    {options.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
  </select></label>
}
