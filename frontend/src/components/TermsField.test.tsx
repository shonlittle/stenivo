import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { MAX_TERMS, TermsField } from './TermsField'

const setup = (terms: string[] = [], locked = false) => {
  const onSave = vi.fn(() => Promise.resolve())
  render(<TermsField terms={terms} locked={locked} onSave={onSave} />)
  return { onSave, box: screen.getByLabelText('Names and terms') }
}

describe('TermsField', () => {
  it('saves one term per line, tidied, when the field is left', async () => {
    const { onSave, box } = setup(['Quorvia'])
    await userEvent.type(box, '\n  Zentrix   Cloud \n\nquorvia')
    expect(onSave).not.toHaveBeenCalled()
    expect(screen.getByText(`2 of ${MAX_TERMS}`)).toBeInTheDocument()
    await userEvent.tab()
    expect(onSave).toHaveBeenCalledExactlyOnceWith(['Quorvia', 'Zentrix Cloud'])
  })

  it('saves nothing when nothing changed', async () => {
    const { onSave, box } = setup(['Quorvia'])
    await userEvent.type(box, '\n\n')
    await userEvent.tab()
    expect(onSave).not.toHaveBeenCalled()
    expect(box).toHaveValue('Quorvia')
  })

  it('can be emptied', async () => {
    const { onSave, box } = setup(['Quorvia'])
    await userEvent.clear(box)
    await userEvent.tab()
    expect(onSave).toHaveBeenCalledExactlyOnceWith([])
  })

  it('explains a list that is too long and keeps the text', async () => {
    const { onSave, box } = setup()
    const text = Array.from({ length: MAX_TERMS + 2 }, (_, i) => `term${i}`).join('\n')
    await userEvent.click(box)
    await userEvent.paste(text)
    await userEvent.tab()
    expect(onSave).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent('Remove 2 to save')
    expect(box).toHaveValue(text)
  })

  it('refuses a line that is too long', async () => {
    const { onSave, box } = setup()
    await userEvent.click(box)
    await userEvent.paste('x'.repeat(61))
    await userEvent.tab()
    expect(onSave).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent('at most 60 characters')
  })

  it('is read-only when the environment sets it', () => {
    const { box } = setup(['Quorvia'], true)
    expect(box).toBeDisabled()
  })
})
