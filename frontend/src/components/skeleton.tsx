/** Placeholders shaped like the content that is loading; the label is for screen readers. */
export function Skeleton({ label, shape = 'rows', count = 3 }: { label: string; shape?: 'rows' | 'tiles' | 'panels'; count?: number }) {
  return <div className={`skeleton skeleton-${shape}`} role="status">
    <span className="visually-hidden">{label}</span>
    {Array.from({ length: count }, (_, index) => <span className="skeleton-item" aria-hidden key={index}>
      <i /><b /><b />
    </span>)}
  </div>
}
