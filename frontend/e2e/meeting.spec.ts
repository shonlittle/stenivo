import { readFile } from 'node:fs/promises'

import { type Page, expect, test } from '@playwright/test'

// A transcript line that has been saved, not a live (interim) one: stopping on
// an interim can leave nothing saved when the utterance is too short to keep.
function savedLine(page: Page) {
  return page
    .getByLabel('Transcript')
    .locator('li[data-segment-id]')
    .filter({ hasText: 'Others' })
    .first()
}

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

  // Ask the meeting (demo provider): the answer links to transcript lines.
  await page.getByRole('tab', { name: 'Ask' }).click()
  await page.getByLabel('Ask about this meeting').fill('What was said so far?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const answer = page.getByTestId('chat-answer').first()
  await expect(answer).toContainText('Demo answer', { timeout: 15_000 })
  await answer
    .getByRole('button', { name: /show source at/i })
    .first()
    .click()
  await expect(transcript.locator('li.bg-accent-soft')).toHaveCount(1)

  await page.getByRole('tab', { name: 'My notes' }).click()
  await page.getByRole('textbox', { name: 'My notes' }).fill('Decide on the launch date')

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
  await expect(page.getByRole('textbox', { name: 'My notes' })).toHaveValue(
    'Decide on the launch date',
  )
  await page.getByRole('tab', { name: 'Transcript' }).click()
  await expect(transcript.locator('li').first()).toBeVisible()
})

test('find a meeting in history, name its speakers, export and delete it', async ({ page }) => {
  // Record a short meeting with one participant.
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill('E2E retro')
  await page.getByLabel('Participants').fill('Dana')
  await page.getByRole('button', { name: 'Start recording' }).click()
  const dialog = page.getByRole('dialog', { name: 'Before you record' })
  await dialog.getByLabel(/participants know/i).check()
  await dialog.getByRole('button', { name: 'Start recording' }).click()
  const transcript = page.getByLabel('Transcript')
  await expect(transcript.getByText('Me', { exact: true }).first()).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })

  // Ask across meetings (demo provider): a citation opens the meeting at that line.
  await page.getByRole('link', { name: 'Ask', exact: true }).click()
  await page.getByLabel('Your question').fill('Which speech was recorded?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const answer = page.getByTestId('library-answer')
  await expect(answer).toContainText('Demo answer', { timeout: 15_000 })
  await expect(page).toHaveURL(/\/ask\/[\w-]+$/)
  await expect(page.getByRole('navigation', { name: 'Conversations' })).toContainText(
    'Which speech was recorded?',
  )
  await answer.getByRole('link', { name: /^Open E2E retro at / }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+\?segment=\d+$/)
  await expect(page.getByRole('tab', { name: 'Transcript' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await expect(transcript.locator('[data-segment-id].ring-1')).toBeVisible()

  // Find it in Meeting History by searching its title.
  await page.getByRole('link', { name: 'Meeting History' }).click()
  await page.getByRole('searchbox').fill('retro')
  const row = page.getByRole('link', { name: 'E2E retro' })
  await expect(row).toBeVisible()
  await expect(page.getByRole('link', { name: 'E2E planning' })).toHaveCount(0)
  await row.click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+$/)

  // Tabs follow the WAI-ARIA pattern: arrow keys move between them.
  await page.getByRole('tab', { name: 'AI notes' }).focus()
  await page.keyboard.press('ArrowRight')
  await expect(page.getByRole('tab', { name: 'Ask' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('tab', { name: 'Ask' })).toBeFocused()

  // Say a speaker is Dana: the transcript and exports use the name.
  await page.getByRole('tab', { name: 'People' }).click()
  await page
    .getByLabel(/^Who is /)
    .first()
    .selectOption({ label: 'Dana' })
  await page.getByRole('tab', { name: 'Transcript' }).click()
  await expect(transcript.getByText('Dana', { exact: true }).first()).toBeVisible()

  await page.getByRole('button', { name: /export/i }).click()
  const downloading = page.waitForEvent('download')
  await page.getByRole('menuitem', { name: 'JSON (.json)' }).click()
  const exported = JSON.parse(await readFile((await (await downloading).path()) ?? '', 'utf8')) as {
    meeting: { title: string }
    transcript: { speaker: string }[]
  }
  expect(exported.meeting.title).toBe('E2E retro')
  expect(exported.transcript.map((s) => s.speaker)).toContain('Dana')

  // Delete it; it is gone from history.
  await page.getByRole('button', { name: 'Delete meeting' }).click()
  await page
    .getByRole('dialog', { name: 'Delete this meeting?' })
    .getByRole('button', { name: 'Delete' })
    .click()
  await expect(page).toHaveURL(/\/meetings$/)
  await expect(page.getByRole('link', { name: 'E2E planning' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'E2E retro' })).toHaveCount(0)
})

test('an in-person meeting labels voices and lists them under People', async ({ page }) => {
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill('E2E in person')
  await page.getByText('In person', { exact: true }).click()
  await page.getByLabel('How many people will talk?').selectOption('2')
  await page.getByRole('button', { name: 'Start recording' }).click()
  const dialog = page.getByRole('dialog', { name: 'Before you record' })
  await dialog.getByLabel(/participants know/i).check()
  await dialog.getByRole('button', { name: 'Start recording' }).click()

  const transcript = page.getByLabel('Transcript')
  await expect(transcript.getByText('Speaker 1', { exact: true }).first()).toBeVisible({
    timeout: 15_000,
  })
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('tab', { name: 'People' }).click()
  await expect(page.getByLabel('Who is Speaker 1?')).toBeVisible()
})

test('a job interview uses the interview template for its notes', async ({ page }) => {
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill('E2E interview')
  const choice = page.getByTestId('template-choice')
  await expect(choice).toContainText('General meeting')
  await page.getByLabel('Type').selectOption('job_interview')
  await expect(choice).toContainText('Job interview')
  await expect(choice).toContainText('Strengths shown')

  await page.getByRole('button', { name: 'Start recording' }).click()
  const dialog = page.getByRole('dialog', { name: 'Before you record' })
  await dialog.getByLabel(/participants know/i).check()
  await dialog.getByRole('button', { name: 'Start recording' }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+\/live$/)

  const transcript = page.getByLabel('Transcript')
  await expect(transcript.getByText('Others', { exact: true }).first()).toBeVisible({
    timeout: 15_000,
  })
  await expect(transcript.getByText('Me', { exact: true }).first()).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: /refresh notes/i }).click()
  const aiNotes = page.getByLabel('AI notes')
  await expect(aiNotes.getByTestId('note').first()).toContainText('Demo ', { timeout: 15_000 })
  await expect(aiNotes.getByRole('heading', { name: 'Strengths shown' })).toBeVisible()
  await expect(aiNotes.getByRole('heading', { name: 'Key discussion points' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('tab', { name: 'Details' }).click()
  await expect(page.getByText('Job interview', { exact: true }).last()).toBeVisible()
})

test('an action item from a meeting can be ticked on the Action items page', async ({ page }) => {
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill('E2E tasks')
  await page.getByRole('button', { name: 'Start recording' }).click()
  const dialog = page.getByRole('dialog', { name: 'Before you record' })
  await dialog.getByLabel(/participants know/i).check()
  await dialog.getByRole('button', { name: 'Start recording' }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+\/live$/)
  const transcript = page.getByLabel('Transcript')
  await expect(transcript.getByText('Others', { exact: true }).first()).toBeVisible({
    timeout: 15_000,
  })
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('tab', { name: 'AI notes' }).click()
  await expect(page.getByRole('region', { name: 'Summary' })).toContainText('Demo summary', {
    timeout: 15_000,
  })

  await page.getByRole('link', { name: 'Action items' }).click()
  const task = 'Demo action item: share these notes with the team.'
  // The synthetic transcript states no deadline, so the item has no date.
  const row = page
    .getByRole('region', { name: 'No date' })
    .getByRole('listitem')
    .filter({ hasText: 'E2E tasks' })
  await expect(row.getByText(task)).toBeVisible()
  await row.getByRole('checkbox', { name: `Mark "${task}" done` }).click()
  await expect(page.getByRole('listitem').filter({ hasText: 'E2E tasks' })).toHaveCount(0)

  await page.getByRole('combobox', { name: 'Status' }).selectOption('done')
  await expect(page.getByRole('listitem').filter({ hasText: 'E2E tasks' })).toHaveCount(1)
})

test('a finished meeting gets a follow-up draft to copy or open in Mail', async ({ page }) => {
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill('E2E follow-up')
  await page.getByRole('button', { name: 'Start recording' }).click()
  const dialog = page.getByRole('dialog', { name: 'Before you record' })
  await dialog.getByLabel(/participants know/i).check()
  await dialog.getByRole('button', { name: 'Start recording' }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+\/live$/)
  await expect(savedLine(page)).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('tab', { name: 'AI notes' }).click()
  await expect(page.getByRole('region', { name: 'Summary' })).toContainText('Demo summary', {
    timeout: 15_000,
  })

  await page.getByRole('tab', { name: 'Follow-up' }).click()
  await page.getByRole('textbox', { name: 'Instruction (optional)' }).fill('short')
  await page.getByRole('button', { name: 'Write follow-up' }).click()
  const draft = page.getByRole('form', { name: 'Follow-up draft' })
  await expect(draft.getByLabel('Subject')).toHaveValue('Follow-up: E2E follow-up')
  await expect(draft.getByLabel('Message')).toHaveValue(/Demo action item: share these notes/)
  await expect(draft.getByRole('link', { name: 'Open in Mail' })).toHaveAttribute(
    'href',
    /^mailto:\?subject=Follow-up%3A%20E2E%20follow-up&body=/,
  )

  // An edit survives a reload.
  await draft.getByLabel('Subject').fill('Thanks for today')
  await draft.getByRole('button', { name: 'Save changes' }).click()
  await expect(draft.getByText(/Edited by you/)).toBeVisible()
  await page.reload()
  await page.getByRole('tab', { name: 'Follow-up' }).click()
  await expect(page.getByLabel('Subject')).toHaveValue('Thanks for today')
})

test('a meeting saved for later gets a prep brief from the last one, then starts', async ({
  page,
}) => {
  // An earlier meeting with Robin, finished, with the demo notes.
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill('E2E prep earlier')
  await page.getByLabel('Participants').fill('Robin Prep')
  await page.getByRole('button', { name: 'Start recording' }).click()
  const dialog = page.getByRole('dialog', { name: 'Before you record' })
  await dialog.getByLabel(/participants know/i).check()
  await dialog.getByRole('button', { name: 'Start recording' }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+\/live$/)
  await expect(savedLine(page)).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('tab', { name: 'AI notes' }).click()
  await expect(page.getByRole('region', { name: 'Summary' })).toContainText('Demo summary', {
    timeout: 15_000,
  })

  // The next meeting with Robin, saved for later: nothing is recorded.
  await page.goto('/meetings/new')
  await page.getByLabel('Title').fill('E2E prep next')
  await page.getByLabel('Participants').fill('Robin Prep')
  await page.getByRole('button', { name: 'Save for later' }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+$/)
  await expect(page.getByRole('tab', { name: 'Prep', selected: true })).toBeVisible()

  const related = page.getByRole('region', { name: 'Earlier meetings' })
  await expect(related.getByRole('link', { name: 'E2E prep earlier' })).toBeVisible()
  await expect(related).toContainText('with Robin Prep')
  await expect(page.getByRole('region', { name: 'Open action items' })).toContainText(
    'Demo action item: share these notes with the team.',
  )

  await page.getByRole('button', { name: 'Write brief' }).click()
  await expect(page.getByRole('list', { name: 'Brief' })).toContainText(
    'Check on: Demo action item: share these notes with the team.',
  )
  await expect(page.getByRole('list', { name: 'Suggested agenda' })).toContainText(
    'Open action items',
  )

  // The brief is kept; Start records the saved meeting.
  await page.reload()
  await expect(page.getByRole('list', { name: 'Brief' })).toBeVisible()
  await page.getByRole('button', { name: 'Start recording' }).click()
  const consent = page.getByRole('dialog', { name: 'Before you record' })
  await consent.getByLabel(/participants know/i).check()
  await consent.getByRole('button', { name: 'Start recording' }).click()
  await expect(page.getByText('REC', { exact: true })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('tab', { name: 'Prep' }).click()
  await expect(page.getByRole('list', { name: 'Brief' })).toBeVisible()
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
})

test('two finished meetings on the same subject share a topic', async ({ page }) => {
  // The demo provider names a topic from the title and reuses it when a title mentions it.
  for (const title of ['E2E Zephyrcast kickoff', 'E2E Zephyrcast check-in']) {
    await page.goto('/meetings/new')
    await page.getByLabel('Title').fill(title)
    await page.getByRole('button', { name: 'Start recording' }).click()
    const dialog = page.getByRole('dialog', { name: 'Before you record' })
    await dialog.getByLabel(/participants know/i).check()
    await dialog.getByRole('button', { name: 'Start recording' }).click()
    await expect(page).toHaveURL(/\/meetings\/[\w-]+\/live$/)
    await expect(savedLine(page)).toBeVisible({ timeout: 15_000 })
    await page.getByRole('button', { name: 'Stop' }).click()
    await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
    const chips = page.getByRole('group', { name: 'Topics' })
    await expect(chips.getByRole('link', { name: 'Zephyrcast' })).toBeVisible({ timeout: 15_000 })
  }

  await page.getByRole('link', { name: 'Topics' }).click()
  const row = page.getByRole('listitem').filter({ hasText: 'Zephyrcast' })
  await expect(row).toContainText('2 meetings')
  await row.getByRole('link', { name: 'Zephyrcast' }).click()
  await expect(page.getByRole('heading', { name: 'Zephyrcast' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'E2E Zephyrcast kickoff' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'E2E Zephyrcast check-in' })).toBeVisible()

  // History filters by the topic.
  await page.getByRole('link', { name: 'Meeting History' }).click()
  await page.getByRole('combobox', { name: 'Topic' }).selectOption({ label: 'Zephyrcast' })
  await expect(page.getByRole('status')).toHaveText('2 meetings')
})

test('an event from the calendar fills a meeting saved for later', async ({ page }) => {
  // Off until turned on in Settings; the demo calendar says yes when asked.
  await page.goto('/settings')
  // Controlled by the saved setting: it ticks once the save returns.
  const toggle = page.getByLabel(/Show upcoming meetings from Calendar/)
  await toggle.click()
  await expect(toggle).toBeChecked()
  await expect(page.getByText('Calendar access is allowed.')).toBeVisible()
  await expect(page.getByRole('checkbox', { name: /^Work/ })).toBeChecked()

  await page.goto('/meetings/new')
  const upcoming = page.getByRole('region', { name: 'Upcoming' })
  await expect(upcoming.getByText('Happening now')).toBeVisible()
  await expect(upcoming.getByRole('button', { name: /Pricing review/ })).toBeVisible()
  // All-day and declined events are left out.
  await expect(upcoming).not.toContainText('Office closed')
  await expect(upcoming).not.toContainText('Optional lunch talk')

  await upcoming.getByRole('button', { name: /Team weekly sync/ }).click()
  await expect(page.getByLabel('Title')).toHaveValue('Team weekly sync')
  await expect(page.getByLabel('Participants')).toHaveValue('Ada Park, Ravi Shah, Me')
  await expect(page.getByText(/From your calendar:/)).toBeVisible()
  await page.getByRole('button', { name: 'Save for later' }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+$/)

  await page.getByRole('tab', { name: 'People' }).click()
  await expect(page.getByLabel('Email 1')).toHaveValue('ada@example.com')
  await expect(page.getByLabel('Email 3')).toHaveValue('')
  await page.getByRole('tab', { name: 'Details' }).click()
  await expect(page.getByText('Scheduled', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Join' })).toHaveAttribute(
    'href',
    'https://zoom.us/j/5550100?pwd=demo',
  )
})

test('a calendar meeting that is starting asks to record it', async ({ page }) => {
  // The demo's "Design review" starts a minute after launch, with the default
  // one-minute lead it is due at once; the calendar is on from the test above.
  await page.goto('/settings')
  const toggle = page.getByLabel(/Show upcoming meetings from Calendar/)
  if (!(await toggle.isChecked())) {
    await toggle.click()
    await expect(toggle).toBeChecked()
  }
  await expect(
    page.getByRole('checkbox', { name: /Remind me to record when a calendar meeting starts/ }),
  ).toBeChecked()

  await page.goto('/meetings')
  const banner = page.getByRole('region', { name: 'Meeting starting' })
  await expect(banner).toContainText('Design review', { timeout: 20_000 })
  await expect(banner).toContainText('2 people')
  await expect(banner.getByRole('button', { name: 'Join and record' })).toBeVisible()

  await banner.getByRole('button', { name: 'Record', exact: true }).click()
  const consent = page.getByRole('dialog', { name: 'Before you record' })
  await consent.getByLabel(/participants know/i).check()
  await consent.getByRole('button', { name: 'Start recording' }).click()
  await expect(page).toHaveURL(/\/meetings\/[\w-]+\/live$/)
  await expect(page.getByLabel('Meeting title')).toHaveValue('Design review')
  await expect(page.getByText('REC', { exact: true })).toBeVisible({ timeout: 15_000 })
  // Answered, and nothing is asked while recording.
  await expect(banner).toHaveCount(0)
  const meetingUrl = page.url().replace(/\/live$/, '')
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 15_000 })
  await page.goto(meetingUrl)
  await page.getByRole('tab', { name: 'Details' }).click()
  await expect(page.getByText('Scheduled', { exact: true })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Join' })).toHaveAttribute(
    'href',
    'https://example.webex.com/meet/design',
  )
  // The event was recorded: it isn't asked again.
  await expect(banner).toHaveCount(0)
})

/** Two "people" (pitches) taking turns, as a 16-bit mono WAV file. */
function conversation(turns: number): Buffer {
  const rate = 16_000
  const samples: number[] = []
  const add = (seconds: number, hz: number) => {
    for (let i = 0; i < seconds * rate; i++) {
      samples.push(hz ? Math.round(6000 * Math.sin((2 * Math.PI * hz * i) / rate)) : 0)
    }
  }
  for (let i = 0; i < turns; i++) {
    add(2, i % 2 ? 600 : 200)
    add(1.5, 0)
  }
  const wav = Buffer.alloc(44 + samples.length * 2)
  wav.write('RIFF', 0)
  wav.writeUInt32LE(36 + samples.length * 2, 4)
  wav.write('WAVEfmt ', 8)
  wav.writeUInt32LE(16, 16)
  wav.writeUInt16LE(1, 20)
  wav.writeUInt16LE(1, 22)
  wav.writeUInt32LE(rate, 24)
  wav.writeUInt32LE(rate * 2, 28)
  wav.writeUInt16LE(2, 32)
  wav.writeUInt16LE(16, 34)
  wav.write('data', 36)
  wav.writeUInt32LE(samples.length * 2, 40)
  samples.forEach((s, i) => wav.writeInt16LE(s, 44 + i * 2))
  return wav
}

test('import a recording: transcript with speakers, notes and summary', async ({ page }) => {
  await page.goto('/meetings/new')
  await page.getByRole('link', { name: 'Import a recording' }).click()

  const input = page.getByLabel('Recording file')
  await input.setInputFiles({
    name: 'notes.m4a',
    mimeType: 'audio/mp4',
    buffer: Buffer.from('this is not audio'),
  })
  await expect(page.getByRole('alert')).toContainText('no sound Stenivo can read')

  await input.setInputFiles({
    name: 'Site_visit.wav',
    mimeType: 'audio/wav',
    buffer: conversation(8),
  })
  await expect(page.getByLabel('Title')).toHaveValue('Site visit')
  await page.getByLabel('Recorded on').fill('2026-03-05T09:30')
  await page.getByRole('button', { name: 'Import', exact: true }).click()

  await expect(page).toHaveURL(/\/meetings\/[\w-]+$/)
  await expect(page.getByText('Saved', { exact: true })).toBeVisible({ timeout: 30_000 })
  await page.getByRole('tab', { name: 'Transcript' }).click()
  const transcript = page.getByLabel('Transcript')
  await expect(transcript.locator('li[data-segment-id]')).toHaveCount(8)
  await expect(transcript.getByText('Speaker 1', { exact: true }).first()).toBeVisible()
  await expect(transcript.getByText('Speaker 2', { exact: true }).first()).toBeVisible()
  await page.getByRole('tab', { name: 'Details' }).click()
  await expect(page.getByText(/Mar 5/).first()).toBeVisible()
  await expect(page.getByRole('button', { name: /recording/i })).toHaveCount(0)
})
