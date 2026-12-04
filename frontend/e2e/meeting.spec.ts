import { readFile } from 'node:fs/promises'

import { expect, test } from '@playwright/test'

test('record, pause, resume and stop a meeting; transcript survives a reload', async ({ page }) => {
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill('E2E planning')
  await page.getByRole('button', { name: 'Start recording' }).click()

  const dialog = page.getByRole('dialog', { name: 'Before you record' })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel(/participants know/i).check()
  await dialog.getByRole('button', { name: 'Start recording' }).click()

  await expect(page).toHaveURL(/\/meetings\/[\w-]+\/live$/)
  await expect(page).toHaveTitle('● REC — Stenivo')
  await expect(page.getByText('REC', { exact: true })).toBeVisible()
  const transcript = page.getByLabel('Transcript')
  await expect(transcript.getByText('Others', { exact: true }).first()).toBeVisible({
    timeout: 15_000,
  })
  await expect(transcript.getByText('Me', { exact: true }).first()).toBeVisible({ timeout: 15_000 })

  // AI notes (demo provider): refresh on demand, then follow an evidence link.
  const aiNotes = page.getByLabel('AI notes')
  await page.getByRole('button', { name: /refresh notes/i }).click()
  const note = aiNotes.getByTestId('note').first()
  await expect(note).toContainText('Demo ', { timeout: 15_000 })
  await note
    .getByRole('button', { name: /show source at/i })
    .first()
    .click()
  await expect(transcript.locator('li.bg-accent-soft')).toHaveCount(1)
  await expect(page.getByText(/1 AI call/)).toBeVisible()

  await page.getByRole('tab', { name: 'My notes' }).click()
  await page.getByLabel('My notes').fill('Decide on the launch date')

  await page.getByRole('button', { name: 'Pause' }).click()
  await expect(page.getByText('Paused', { exact: true })).toBeVisible()
  const pausedAt = await page.getByLabel('Elapsed time').textContent()
  await page.waitForTimeout(1500)
  await expect(page.getByLabel('Elapsed time')).toHaveText(pausedAt ?? '')
  await page.getByRole('button', { name: 'Resume' }).click()
  await expect(page.getByText('REC', { exact: true })).toBeVisible()

  // Reload mid-meeting: the socket reconnects and the transcript catches up.
  const linesBefore = await transcript.locator('li').count()
  await page.reload()
  // Interim lines (one per source) may vanish on reload; saved lines must not.
  await expect
    .poll(() => transcript.locator('li').count(), { timeout: 10_000 })
    .toBeGreaterThanOrEqual(Math.max(1, linesBefore - 2))

  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await expect(page).toHaveTitle('Stenivo')
  await expect(page.getByLabel('Meeting title')).toHaveValue('E2E planning')

  // Post-meeting processing (demo provider) wrote the summary.
  await page.getByRole('tab', { name: 'AI notes' }).click()
  await expect(page.getByRole('region', { name: 'Summary' })).toContainText('Demo summary')
  await expect(page.getByRole('button', { name: /refresh notes/i })).toHaveCount(0)

  // Export the meeting as Markdown.
  await page.getByRole('button', { name: /export/i }).click()
  const downloading = page.waitForEvent('download')
  await page.getByRole('menuitem', { name: 'Markdown (.md)' }).click()
  const download = await downloading
  expect(download.suggestedFilename()).toMatch(/^\d{4}-\d\d-\d\d-e2e-planning\.md$/)
  const exported = await readFile((await download.path()) ?? '', 'utf8')
  expect(exported).toContain('# E2E planning')
  expect(exported).toContain('## Summary')
  expect(exported).toContain('Decide on the launch date')
  expect(exported).toContain('## Transcript')

  await page.reload()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await expect(aiNotes.getByTestId('note').first()).toContainText('Demo ')
  await page.getByRole('tab', { name: 'My notes' }).click()
  await expect(page.getByLabel('My notes')).toHaveValue('Decide on the launch date')
  await expect(transcript.locator('li').first()).toBeVisible()
})
