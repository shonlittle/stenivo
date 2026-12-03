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
  await expect(transcript.locator('li')).not.toHaveCount(0)
  expect(await transcript.locator('li').count()).toBeGreaterThanOrEqual(linesBefore - 1)

  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await expect(page).toHaveTitle('Stenivo')
  await expect(page.getByLabel('Meeting title')).toHaveValue('E2E planning')

  await page.reload()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await expect(page.getByLabel('My notes')).toHaveValue('Decide on the launch date')
  await expect(transcript.locator('li').first()).toBeVisible()
})
