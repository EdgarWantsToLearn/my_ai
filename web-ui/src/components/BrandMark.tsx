export function BrandMark({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 36 36" fill="none" aria-hidden="true">
      <rect x="1" y="1" width="34" height="34" rx="10" fill="var(--accent)" fillOpacity=".12" />
      <path d="M25.5 12.5a11 11 0 1 0 2.2 12.2V19H19" stroke="var(--accent)" strokeWidth="2.8" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="27" cy="10" r="2" fill="var(--accent)" />
    </svg>
  )
}
