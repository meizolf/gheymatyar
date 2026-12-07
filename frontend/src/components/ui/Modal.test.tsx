import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState, type ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { Button } from './Button'
import { Modal } from './Modal'

function Dialog({
  onSave = vi.fn(),
  onCancel = vi.fn(),
  onClose = vi.fn(),
  disabled = false,
  busy = false,
  destructive = false,
  children,
}: {
  onSave?: () => void
  onCancel?: () => void
  onClose?: () => void
  disabled?: boolean
  busy?: boolean
  destructive?: boolean
  children?: ReactNode
}) {
  return (
    <Modal
      title="آزمایش"
      onClose={onClose}
      busy={busy}
      actions={
        <>
          <Button
            variant={destructive ? 'danger' : 'primary'}
            data-dialog-default={destructive ? 'destructive' : ''}
            disabled={disabled}
            onClick={onSave}
          >
            ذخیره
          </Button>
          <Button variant="secondary" onClick={onCancel}>
            انصراف
          </Button>
        </>
      }
    >
      {children ?? <input aria-label="نام" />}
    </Modal>
  )
}

describe('Modal keyboard', () => {
  it.each([
    ['text field', () => screen.getByLabelText('نام')],
    ['dialog body', () => screen.getByRole('dialog')],
  ])('Enter in the %s runs the default action once', async (_where, target) => {
    const onSave = vi.fn()
    render(<Dialog onSave={onSave} />)
    expect(screen.getByLabelText('نام')).toHaveFocus() // first text field
    target().focus()
    await userEvent.keyboard('{Enter}')
    await userEvent.keyboard('{Enter}') // before any re-render: locked
    expect(onSave).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['disabled', { disabled: true, busy: false }],
    ['busy', { disabled: false, busy: true }],
  ])('Enter and Escape do nothing while %s', async (_state, props) => {
    const onSave = vi.fn()
    const onClose = vi.fn()
    render(<Dialog onSave={onSave} onClose={onClose} {...props} />)
    await userEvent.keyboard('{Enter}{Escape}')
    fireEvent.click(screen.getByRole('presentation'))
    expect(onSave).not.toHaveBeenCalled()
    expect(onClose).toHaveBeenCalledTimes(props.busy ? 0 : 2)
  })

  it('holding Enter runs the action once', async () => {
    const onSave = vi.fn()
    render(<Dialog onSave={onSave} />)
    await userEvent.keyboard('{Enter>4/}')
    expect(onSave).toHaveBeenCalledTimes(1)
  })

  it('a destructive default runs only from its own focused button', async () => {
    const onSave = vi.fn()
    const onCancel = vi.fn()
    render(<Dialog destructive onSave={onSave} onCancel={onCancel} />)
    await userEvent.keyboard('{Enter}') // focus is in the text field
    expect(onSave).not.toHaveBeenCalled()
    screen.getByRole('button', { name: 'انصراف' }).focus()
    await userEvent.keyboard('{Enter}')
    expect([onSave.mock.calls.length, onCancel.mock.calls.length]).toEqual([0, 1])
    screen.getByRole('button', { name: 'ذخیره' }).focus()
    await userEvent.keyboard('{Enter}')
    expect(onSave).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['textarea', <textarea aria-label="متن" key="t" />],
    ['select', <select aria-label="انتخاب" key="s"><option>a</option></select>],
    ['checkbox', <input type="checkbox" aria-label="گزینه" key="c" />],
    [
      'field that handles Enter itself',
      <input aria-label="جستجو" key="p" onKeyDown={(e) => e.preventDefault()} />,
    ],
  ])('Enter in a %s keeps its own meaning', async (_kind, control) => {
    const onSave = vi.fn()
    render(<Dialog onSave={onSave}>{control}</Dialog>)
    const field = screen.getByRole('dialog').querySelector<HTMLElement>('textarea, select, input')!
    field.focus()
    await userEvent.keyboard('{Enter}')
    if (field.tagName === 'TEXTAREA') {
      expect((field as HTMLTextAreaElement).value).toBe('\n')
    }
    expect(onSave).not.toHaveBeenCalled()
  })

  it('Enter during IME composition does not submit', () => {
    const onSave = vi.fn()
    render(<Dialog onSave={onSave} />)
    fireEvent.keyDown(screen.getByLabelText('نام'), { key: 'Enter', isComposing: true })
    fireEvent.keyDown(screen.getByLabelText('نام'), { key: 'Enter', keyCode: 229 })
    expect(onSave).not.toHaveBeenCalled()
  })

  it('only the topmost dialog answers; closing returns focus to the opener', async () => {
    const outerSave = vi.fn()
    const innerSave = vi.fn()
    function Nested() {
      const [outer, setOuter] = useState(false)
      const [inner, setInner] = useState(false)
      return (
        <>
          <button onClick={() => setOuter(true)}>باز کردن</button>
          {outer ? (
            <Dialog onSave={outerSave} onClose={() => setOuter(false)}>
              <button onClick={() => setInner(true)}>جزئیات</button>
              {inner ? <Dialog onSave={innerSave} onClose={() => setInner(false)} /> : null}
            </Dialog>
          ) : null}
        </>
      )
    }
    const pageKeys = vi.fn()
    window.addEventListener('keydown', pageKeys)
    render(<Nested />)
    await userEvent.click(screen.getByRole('button', { name: 'باز کردن' }))
    await userEvent.click(screen.getByRole('button', { name: 'جزئیات' }))
    expect(screen.getAllByRole('dialog')).toHaveLength(2)

    await userEvent.keyboard('{Enter}')
    expect([outerSave.mock.calls.length, innerSave.mock.calls.length]).toEqual([0, 1])
    await userEvent.keyboard('{Escape}')
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'جزئیات' })).toHaveFocus()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('button', { name: 'باز کردن' })).toHaveFocus()
    // Keys typed inside the dialogs never reached page-level shortcuts.
    expect(pageKeys).not.toHaveBeenCalled()
    window.removeEventListener('keydown', pageKeys)
  })

  it('Tab stays inside the dialog', async () => {
    render(<Dialog />)
    await userEvent.tab()
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'انصراف' })).toHaveFocus()
    await userEvent.tab()
    expect(screen.getByLabelText('نام')).toHaveFocus()
    await userEvent.tab({ shift: true })
    expect(screen.getByRole('button', { name: 'انصراف' })).toHaveFocus()
  })
})
