import { useCallback, useEffect, useId, useRef } from 'react'
import { cn } from '../../lib/utils'

/**
 * A dialog that assistive technology and a keyboard can both actually use.
 *
 * The builder had three of these, written as a bare `<div class="fixed inset-0">`
 * with no role, no label, no focus handling and no Escape. A tester found the
 * assignment dialog absent from the accessibility tree entirely, and ordinary
 * Tab walked straight out of the open dialog and into the project chat
 * underneath it — so the two buttons that dismiss the thing were unreachable
 * in document order.
 *
 * Three copies of the same shell is also why it stayed broken: fixing one
 * would have left two, and nothing connected them. This is the one
 * implementation.
 *
 * What it does, and why each part is load bearing:
 *
 *   `role="dialog"` + `aria-modal`   makes it a dialog rather than an
 *                                    anonymous group, and tells AT the rest of
 *                                    the page is inert while it is open.
 *   `aria-labelledby`                gives it a name. A dialog announced as
 *                                    "dialog" and nothing else tells a screen
 *                                    reader user only that something happened.
 *   focus moved in on open           otherwise focus is still on the trigger,
 *                                    behind the overlay.
 *   focus trapped                    Tab and Shift-Tab cycle within. This is
 *                                    the half the tester hit.
 *   focus restored on close          back to whatever opened it, so the
 *                                    keyboard does not start again at the top
 *                                    of the document.
 *   Escape closes                    the expected exit, and the only one
 *                                    available before focus was handled.
 *
 * Note for anyone re-testing in Safari: Safari does not tab to buttons and
 * links by default — that is "Press Tab to highlight each item on a webpage"
 * in Advanced settings, off by default, and it is why Option-Tab was needed.
 * That part is a browser preference, not this component. The trap is ours.
 */
/**
 * The last thing the user interacted with, for focus restoration.
 *
 * `document.activeElement` is not enough. Safari — following the macOS
 * convention — does NOT focus a button when you click it, so at the moment a
 * dialog opens from a button click the active element is `<body>`, and there
 * is nothing to hand focus back to on close. A tester measured exactly that:
 * the assignment dialog restored correctly (they had tabbed to its trigger)
 * and the three opened by mouse all returned focus to BODY.
 *
 * Recorded on `pointerdown` in the capture phase, so it is the trigger itself
 * rather than whatever the click eventually focuses.
 */
let lastPointerTarget: HTMLElement | null = null

/**
 * Where to look when the trigger itself is gone.
 *
 * Some dialogs replace the control that opened them: drafting a sheet swaps
 * the row's "draft" button for a "review" one before the dialog mounts, so by
 * the time it closes the original element is detached and focusing it does
 * nothing — focus lands on `<body>`. A tester measured exactly that, and only
 * on the one dialog whose trigger is replaced.
 *
 * So a row can declare `data-focus-scope="<id>"`, and closing falls back to
 * the first focusable inside whatever element carries that id NOW — which is
 * the replacement control, in the place the user was looking.
 */
let lastPointerScope: string | null = null

if (typeof document !== 'undefined') {
  document.addEventListener(
    'pointerdown',
    (e) => {
      const el = e.target as HTMLElement | null
      lastPointerTarget =
        el?.closest?.<HTMLElement>('button, a[href], [role="button"], [tabindex]') ??
        null
      lastPointerScope =
        el?.closest?.<HTMLElement>('[data-focus-scope]')?.dataset.focusScope ?? null
    },
    true,
  )
}

export default function Modal({
  title,
  onClose,
  children,
  className,
  labelledBy,
  overlayClassName,
}: {
  /** Accessible name. Omit only when passing `labelledBy` for a title you
   *  render yourself. */
  title?: string
  onClose: () => void
  children: React.ReactNode
  className?: string
  /** Id of an element inside `children` that names the dialog. */
  labelledBy?: string
  /** Overrides on the overlay — for dialogs taller than the viewport, which
   *  scroll the overlay and top-align rather than centring. */
  overlayClassName?: string
}) {
  const panelRef = useRef<HTMLDivElement>(null)
  const restoreTo = useRef<HTMLElement | null>(null)
  const restoreScope = useRef<string | null>(null)
  const generatedId = useId()
  const titleId = labelledBy ?? `${generatedId}-title`

  const focusable = useCallback((): HTMLElement[] => {
    const root = panelRef.current
    if (!root) return []
    return Array.from(
      root.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), ' +
          'select:not([disabled]), textarea:not([disabled]), ' +
          '[tabindex]:not([tabindex="-1"])',
      ),
      // offsetParent is null for anything display:none — a hidden control is
      // not a stop on the way round.
    ).filter((el) => el.offsetParent !== null || el === document.activeElement)
  }, [])

  // Move focus in, and put it back where it came from on the way out.
  useEffect(() => {
    // The focused element if there is one, otherwise the control that was
    // clicked — because in Safari a clicked button is not focused, so on the
    // three dialogs opened by mouse there was nothing here at all and focus
    // went back to BODY.
    const active = document.activeElement as HTMLElement | null
    restoreTo.current =
      active && active !== document.body ? active : lastPointerTarget
    restoreScope.current = lastPointerScope
    const first = focusable()[0]
    // The panel itself is the fallback target, so a dialog whose only content
    // is text still takes focus rather than leaving it behind the overlay.
    ;(first ?? panelRef.current)?.focus()

    const { overflow } = document.body.style
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = overflow
      // Only if it is still in the document. A trigger inside a row that the
      // dialog's own action removed cannot take focus, and calling focus() on
      // a detached node silently leaves it on BODY — so fall back to whatever
      // now stands in its place in the same row.
      const target = restoreTo.current
      if (target?.isConnected) {
        target.focus()
        return
      }
      const scope = restoreScope.current
      if (!scope) return
      const row = document.querySelector<HTMLElement>(
        `[data-focus-scope="${CSS.escape(scope)}"]`,
      )
      row
        ?.querySelector<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), ' +
            'select:not([disabled]), textarea:not([disabled]), ' +
            '[tabindex]:not([tabindex="-1"])',
        )
        ?.focus()
    }
  }, [focusable])

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'Escape') {
      e.stopPropagation()
      onClose()
      return
    }
    if (e.key !== 'Tab') return

    const items = focusable()
    if (items.length === 0) {
      // Nothing to move to — hold focus on the panel rather than letting it
      // escape to the page behind.
      e.preventDefault()
      return
    }
    const first = items[0]
    const last = items[items.length - 1]
    const active = document.activeElement

    if (e.shiftKey && (active === first || active === panelRef.current)) {
      e.preventDefault()
      last.focus()
    } else if (!e.shiftKey && active === last) {
      e.preventDefault()
      first.focus()
    }
  }

  return (
    <div
      className={cn(
        'fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/40',
        overlayClassName,
      )}
      // Backdrop only. A click that STARTED inside the panel and ended here —
      // dragging to select text past the edge — must not dismiss the dialog
      // and lose what the person typed.
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={onKeyDown}
        className={cn(
          'w-full rounded-xl bg-white dark:bg-zinc-950 border border-gray-200',
          'dark:border-zinc-800 shadow-xl outline-none',
          className,
        )}
      >
        {/* Rendered when the caller passes a plain `title`. Callers that lay
            out their own header pass `labelledBy` instead and this is
            skipped — but one or the other is always present, so the dialog
            always has a name. */}
        {title && !labelledBy && (
          <h2 id={titleId} className="sr-only">
            {title}
          </h2>
        )}
        {children}
      </div>
    </div>
  )
}
