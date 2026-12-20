export function BrandMark({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" fill="none" aria-hidden="true">
      <g stroke="#1267F7" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M24 3C10 3 10 29 24 37C38 29 38 3 24 3Z" />
        <path d="M24 3C10 3 10 29 24 37C38 29 38 3 24 3Z" transform="rotate(120 24 24)" />
        <path d="M24 3C10 3 10 29 24 37C38 29 38 3 24 3Z" transform="rotate(240 24 24)" />
      </g>
    </svg>
  )
}
