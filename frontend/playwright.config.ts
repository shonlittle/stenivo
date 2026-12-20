import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { defineConfig } from '@playwright/test'

const PORT = 8790
// Fresh, throwaway data folder per run; synthetic audio, a fake transcriber
// and the demo notes provider, so no microphones, models or network are involved.
const dataDir = mkdtempSync(join(tmpdir(), 'stenivo-e2e-'))

export default defineConfig({
  testDir: './e2e',
  // Needs audio that goes quiet and short waits: its own server, playwright.meeting-end.config.ts.
  testIgnore: 'meeting-end.spec.ts',
  timeout: 60_000,
  // No retries: the server is shared and only one meeting records at a time,
  // so a retry would start while the failed attempt is still recording.
  retries: 0,
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    channel: 'chrome', // the installed Chrome; no browser download needed
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'npm run build && cd .. && uv run stenivo',
    url: `http://127.0.0.1:${PORT}/api/health`,
    timeout: 120_000,
    reuseExistingServer: false,
    stdout: 'ignore',
    env: {
      STENIVO_PORT: String(PORT),
      STENIVO_DATA_DIR: dataDir,
      STENIVO_AUDIO_BACKEND: 'synthetic',
      STENIVO_STT_PROVIDER: 'fake',
      STENIVO_LLM_PROVIDER: 'fake',
      STENIVO_SPEAKER_EMBEDDER: 'fake',
      STENIVO_SECRET_STORE: 'memory',
      STENIVO_INTERIM_INTERVAL_SECONDS: '0.5',
      STENIVO_CALENDAR: 'fake', // two demo events instead of this Mac's Calendar
    },
  },
})
