import { cn } from '../../lib/utils'

interface SkeletonProps {
  className?: string
}

export function Skeleton({ className }: SkeletonProps) {
  return (
    <div
      className={cn(
        'rounded-md bg-gray-200 dark:bg-zinc-800 shimmer',
        className,
      )}
    />
  )
}

export function ReviewRowSkeleton() {
  return (
    <div className="flex items-center justify-between px-4 py-4 border-b border-gray-100 dark:border-zinc-800 last:border-0">
      <div className="flex flex-col gap-2 flex-1">
        <Skeleton className="h-4 w-48" />
        <Skeleton className="h-3 w-32" />
      </div>
      <div className="flex items-center gap-3">
        <Skeleton className="h-6 w-16 rounded-full" />
        <Skeleton className="h-6 w-20 rounded-full" />
        <Skeleton className="h-4 w-4 rounded" />
      </div>
    </div>
  )
}
