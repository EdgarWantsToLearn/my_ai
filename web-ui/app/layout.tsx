import type { Metadata, Viewport } from 'next'
import './globals.css'
import { NoZoom } from '@/src/components/NoZoom'

export const metadata: Metadata = {
  title: 'AI Agent',
  description: 'Autonomous coding agent powered by Claude',
}

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  maximumScale: 1,
  userScalable: false,
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="antialiased">
        <NoZoom />
        {children}
      </body>
    </html>
  )
}
