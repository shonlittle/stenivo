import { describe, expect, it } from 'vitest'

import { speakerStyle } from './speakers'

describe('speakerStyle', () => {
  it('gives each in-person voice its own colour and repeats after six', () => {
    const styles = [1, 2, 3, 4, 5, 6].map((n) => speakerStyle(`Speaker ${n}`))
    expect(new Set(styles).size).toBe(6)
    expect(speakerStyle('Speaker 7')).toBe(speakerStyle('Speaker 1'))
  })

  it('keeps the source labels and leaves others plain', () => {
    expect(speakerStyle('Me')).toBe('text-accent')
    expect(speakerStyle('Others')).toBe('text-success')
    expect(speakerStyle('Speaker')).toBe('')
    expect(speakerStyle('Ana')).toBe('')
  })
})
