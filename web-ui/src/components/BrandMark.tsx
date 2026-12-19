export function BrandMark({ size = 20 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" fill="none" aria-hidden="true">
      <g stroke="#1267F7" strokeWidth="4.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M24 4C16 4 13 10 15 17C17 23 21 26 24 29C27 26 31 23 33 17C35 10 32 4 24 4Z" />
        <path d="M24 4C16 4 13 10 15 17C17 23 21 26 24 29C27 26 31 23 33 17C35 10 32 4 24 4Z" transform="rotate(120 24 24)" />
        <path d="M24 4C16 4 13 10 15 17C17 23 21 26 24 29C27 26 31 23 33 17C35 10 32 4 24 4Z" transform="rotate(240 24 24)" />
      </g>
    </svg>
  )
}
