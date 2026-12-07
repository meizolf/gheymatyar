import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react'
import { Button } from './Button'

/*
 * Keyboard contract for every dialog (see the Modal tests):
 * - Enter runs the button marked `data-dialog-default` when it is enabled.
 *   A `data-dialog-default="destructive"` button runs only when it has focus.
 *   A dialog without a marked default ignores Enter, except the built-in
 *   «بستن» of an informational dialog.
 * - Escape calls onClose. While `busy`, Escape, Enter, and backdrop clicks
 *   do nothing, so work in progress is never abandoned from the keyboard.
 * - Enter keeps its own meaning in textareas, selects, buttons, links,
 *   checkboxes, open comboboxes, during IME composition, and when a control
 *   already handled it (preventDefault), e.g. the product search field.
 * - Only the topmost open dialog reacts; focus is trapped inside it and
 *   returns to the element that opened it.
 */

const DEFAULT_SELECTOR = '[data-dialog-default]'
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), ' +
  'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
const TEXT_INPUTS = new Set([
  'text', 'search', 'email', 'number', 'tel', 'url', 'password',
  'date', 'datetime-local', 'month', 'time', 'week',
])
// The lock against a second Enter before the action's busy state renders.
const ENTER_LOCK_MS = 400

const openDialogs: symbol[] = []

function isTop(id: symbol): boolean {
  return openDialogs[openDialogs.length - 1] === id
}

/** Whether Enter on this element belongs to the element itself. */
function enterBelongsToControl(target: HTMLElement): boolean {
  if (target.isContentEditable) return true
  const tag = target.tagName
  if (tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'A' || tag === 'BUTTON') return true
  if (target.getAttribute('aria-expanded') === 'true') return true // open combobox/menu
  if (tag === 'INPUT') return !TEXT_INPUTS.has((target as HTMLInputElement).type)
  return false
}

function focusables(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (el) => !el.closest('[inert]') && el.getAttribute('aria-hidden') !== 'true',
  )
}

function initialFocus(dialog: HTMLElement): HTMLElement {
  const preferred = dialog.querySelector<HTMLElement>('[data-autofocus]')
  if (preferred) return preferred
  const textField = focusables(dialog).find(
    (el) =>
      el.tagName === 'TEXTAREA' ||
      (el.tagName === 'INPUT' && TEXT_INPUTS.has((el as HTMLInputElement).type)),
  )
  if (textField) return textField
  const primary = dialog.querySelector<HTMLButtonElement>(DEFAULT_SELECTOR)
  if (primary && !primary.disabled) return primary
  const actions = dialog.querySelector<HTMLElement>('.modal-actions')
  return (actions && focusables(actions)[0]) || dialog
}

export function Modal({
  title,
  children,
  onClose,
  actions,
  busy = false,
}: {
  title: string
  children: ReactNode
  onClose: () => void
  actions?: ReactNode
  /** An action is in progress: closing and Enter are ignored until it ends. */
  busy?: boolean
}) {
  const titleId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const idRef = useRef<symbol>(Symbol('dialog'))
  const enterLock = useRef<number | null>(null)

  useLayoutEffect(() => {
    const id = idRef.current
    const opener = document.activeElement as HTMLElement | null
    openDialogs.push(id)
    const dialog = dialogRef.current
    if (dialog && !dialog.contains(document.activeElement)) initialFocus(dialog).focus()
    return () => {
      openDialogs.splice(openDialogs.indexOf(id), 1)
      if (enterLock.current !== null) window.clearTimeout(enterLock.current)
      if (opener && opener.isConnected) opener.focus()
    }
  }, [])

  // A re-render means the action's own busy/disabled state is now visible.
  // It also pulls focus back if the focused control was removed.
  useEffect(() => {
    if (enterLock.current !== null) {
      window.clearTimeout(enterLock.current)
      enterLock.current = null
    }
    const dialog = dialogRef.current
    if (dialog && isTop(idRef.current) && !dialog.contains(document.activeElement)) {
      dialog.focus()
    }
  })

  function close() {
    if (!busy) onClose()
  }

  function onKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    // Page shortcuts never see keys typed inside a dialog.
    e.stopPropagation()
    const dialog = dialogRef.current
    if (!dialog || !isTop(idRef.current)) return
    const native = e.nativeEvent
    if (native.isComposing || e.keyCode === 229) return

    if (e.key === 'Tab') {
      const items = focusables(dialog)
      if (items.length === 0) {
        e.preventDefault()
        return
      }
      const first = items[0]
      const last = items[items.length - 1]
      const active = document.activeElement
      if (e.shiftKey && (active === first || active === dialog)) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && active === last) {
        e.preventDefault()
        first.focus()
      }
      return
    }

    if (e.key === 'Escape') {
      if (e.defaultPrevented) return
      const target = e.target as HTMLElement
      if (target.getAttribute('aria-expanded') === 'true') return
      e.preventDefault()
      close()
      return
    }

    if (e.key !== 'Enter' || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey) return
    if (e.defaultPrevented) return
    const target = e.target as HTMLElement
    const primary = dialog.querySelector<HTMLButtonElement>(DEFAULT_SELECTOR)
    const onPrimary = target === primary
    if (!onPrimary && enterBelongsToControl(target)) return
    // From here Enter means "run the default action", at most once.
    e.preventDefault()
    if (e.repeat || busy || enterLock.current !== null) return
    if (!primary || primary.disabled || primary.getAttribute('aria-disabled') === 'true') return
    if (primary.dataset.dialogDefault === 'destructive' && !onPrimary) return
    enterLock.current = window.setTimeout(() => {
      enterLock.current = null
    }, ENTER_LOCK_MS)
    primary.click()
  }

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onKeyDown={onKeyDown}
      onClick={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <div
        ref={dialogRef}
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={busy || undefined}
        tabIndex={-1}
      >
        <h2 id={titleId}>{title}</h2>
        {children}
        <div className="modal-actions">
          {actions ?? (
            <Button variant="secondary" data-dialog-default onClick={onClose}>
              بستن
            </Button>
          )}
        </div>
      </div>
    </div>
  )
}
