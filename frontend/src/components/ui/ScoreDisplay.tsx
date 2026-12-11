import { useEffect, useState } from 'react'
import { cn, scoreColor } from '../../lib/utils'

interface ScoreDisplayProps {
  score: number
  label: string
  className?: string
  size?: 'sm' | 'md' | 'lg'
}

export default function ScoreDisplay({ score, label, className, size = 'lg' }: ScoreDisplayProps) {
  const [displayed, setDisplayed] = useState(0)

  useEffect(() => {
    const duration = 800
    const steps = 40
    const stepDuration = duration / steps
    const increment = score / steps
    let current = 0
    let step = 0

    const timer = setInterval(() => {
      step++
      current = Math.min(Math.round(increment * step), score)
      setDisplayed(current)
      if (step >= steps) clearInterval(timer)
    }, stepDuration)

    return () => clearInterval(timer)
  }, [score])

  const textSizes = {
    sm: 'text-3xl',
    md: 'text-5xl',
    lg: 'text-7xl',
  }

  const labelSizes = {
    sm: 'text-xs',
    md: 'text-sm',
    lg: 'text-base',
  }

  return (
    <div className={cn('flex flex-col items-center', className)}>
      <span className={cn('font-bold tabular-nums leading-none', textSizes[size], scoreColor(score, label))}>
        {displayed}
      </span>
      <span className={cn('mt-1 font-medium text-gray-600 dark:text-zinc-400', labelSizes[size])}>
        {label}
      </span>
    </div>
  )
}
