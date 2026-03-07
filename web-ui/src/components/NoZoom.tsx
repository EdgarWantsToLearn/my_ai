'use client'

import { useEffect } from 'react'

export function NoZoom() {
  useEffect(() => {
    const preventGesture = (e: Event) => {
      e.preventDefault()
    }

    const preventPinch = (e: TouchEvent) => {
      if (e.touches.length > 1) e.preventDefault()
    }

    let lastTouchEnd = 0
    const preventDoubleTap = (e: TouchEvent) => {
      const now = Date.now()
      if (now - lastTouchEnd <= 300) e.preventDefault()
      lastTouchEnd = now
    }

    document.addEventListener('gesturestart', preventGesture, { passive: false })
    document.addEventListener('gesturechange', preventGesture, { passive: false })
    document.addEventListener('gestureend', preventGesture, { passive: false })
    document.addEventListener('touchmove', preventPinch, { passive: false })
    document.addEventListener('touchend', preventDoubleTap, { passive: false })

    return () => {
      document.removeEventListener('gesturestart', preventGesture)
      document.removeEventListener('gesturechange', preventGesture)
      document.removeEventListener('gestureend', preventGesture)
      document.removeEventListener('touchmove', preventPinch)
      document.removeEventListener('touchend', preventDoubleTap)
    }
  }, [])

  return null
}
