import { useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { AnimatePresence, motion } from 'framer-motion'
import { cn } from '../../lib/utils'
import { SeverityBadge, FindingStatusBadge } from './Badge'
import type { Finding, Severity } from '../../types'

const severityBorderColor: Record<Severity, string> = {
  critical: 'border-l-red-500',
  high: 'border-l-orange-500',
  medium: 'border-l-amber-500',
  low: 'border-l-blue-400',
}

interface FindingRowProps {
  finding: Finding
}

export default function FindingRow({ finding }: FindingRowProps) {
  const [open, setOpen] = useState(false)

  return (
    <div
      className={cn(
        'border-l-4 bg-white dark:bg-zinc-900 rounded-r-lg border border-l-0 border-gray-100 dark:border-zinc-800 overflow-hidden transition-colors duration-100',
        severityBorderColor[finding.severity],
        'hover:bg-gray-50 dark:hover:bg-zinc-800/60',
      )}
    >
      <button
        onClick={() => setOpen((o) => !o)}
        className="w-full flex items-center justify-between px-4 py-3 text-left"
        aria-expanded={open}
      >
        <div className="flex items-center gap-3 min-w-0">
          <span className="text-sm font-medium text-gray-900 dark:text-gray-50 truncate">
            {finding.title}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0 ml-3">
          <SeverityBadge severity={finding.severity} />
          <FindingStatusBadge status={finding.status} />
          <ChevronDown
            size={16}
            className={cn(
              'text-gray-400 dark:text-zinc-500 transition-transform duration-200',
              open && 'rotate-180',
            )}
          />
        </div>
      </button>

      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            key="content"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: 'easeInOut' }}
            className="overflow-hidden"
          >
            <div className="px-4 pb-4 space-y-3">
              <p className="text-sm text-gray-600 dark:text-zinc-400 leading-relaxed">
                {finding.description}
              </p>
              {finding.evidence && (
                <div className="rounded-md bg-gray-50 dark:bg-zinc-800 px-3 py-2 border border-gray-100 dark:border-zinc-700">
                  <p className="text-xs font-medium text-gray-500 dark:text-zinc-400 mb-1 uppercase tracking-wide">
                    Evidence
                  </p>
                  <p className="text-xs text-gray-700 dark:text-zinc-300 font-mono leading-relaxed">
                    {finding.evidence}
                  </p>
                </div>
              )}
              <div className="flex items-center gap-2 text-xs text-gray-400 dark:text-zinc-500">
                <span>Agent: {finding.agent}</span>
                <span>·</span>
                <span>Confidence: {Math.round(finding.confidence * 100)}%</span>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
