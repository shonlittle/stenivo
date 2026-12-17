import { type Page, expect, test } from '@playwright/test'

async function startMeeting(page: Page, title: string) {
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill(title)
  await page.getByRole('button', { name: 'Start recording' }).click()
  const dialog = page.getByRole('dialog', { name: 'Before you record' })
  await dialog.getByLabel(/participants know/i).check()
  await dialog.getByRole('button', { name: 'Start recording' }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+\/live$/)
  // The synthetic audio talks for a few seconds, then goes quiet.
  await expect(
    page.getByLabel('Transcript').getByText('Others', { exact: true }).first(),
  ).toBeVisible({ timeout: 15_000 })
}

test('a quiet meeting is asked about; keeping it going stops the question', async ({ page }) => {
  await startMeeting(page, 'E2E keep going')
  const question = page.getByRole('region', { name: 'Has the meeting ended?' })
  await expect(question).toBeVisible({ timeout: 40_000 })
  await expect(question).toContainText('Nobody has spoken for')
  await question.getByRole('button', { name: 'Keep recording' }).click()
  await expect(question).toBeHidden()

  // Nobody speaks again, so it doesn't ask again; the recording carries on.
  await page.waitForTimeout(8_000)
  await expect(question).toBeHidden()
  await expect(page.getByText('REC', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Stop', exact: true }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText(/stopped automatically/i)).toBeHidden()
})

test('nobody answers, so the recording stops by itself and says so', async ({ page }) => {
  await startMeeting(page, 'E2E left running')
  const question = page.getByRole('region', { name: 'Has the meeting ended?' })
  await expect(question).toBeVisible({ timeout: 40_000 })
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 30_000 })
  await expect(question).toBeHidden()
  await expect(page.getByText(/stopped automatically/i)).toContainText('Nobody had spoken since')

  await page.reload()
  await expect(page.getByText(/stopped automatically/i)).toBeVisible()
})
