import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { defineConfig } from '@playwright/test'

import base from './playwright.config.ts'

// Meeting-end detection (M17) needs a meeting that goes quiet, which the shared
// server's endless synthetic speech never does: a server of its own whose
// synthetic audio talks for 4 s, then stays silent, with every wait shortened
// (10 min of silence -> 18 s, the 2 min countdown -> 3.6 s).
const PORT = 8791
const dataDir = mkdtempSync(join(tmpdir(), 'stenivo-e2e-end-'))

export default defineConfig({
  ...base,
  testIgnore: undefined,
  testMatch: 'meeting-end.spec.ts',
  timeout: 120_000,
  use: { ...base.use, baseURL: `http://127.0.0.1:${PORT}` },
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
      STENIVO_SYNTHETIC_TALK_SECONDS: '4',
      STENIVO_END_TIMING_SCALE: '0.03',
      STENIVO_NOTIFY_MEETING_END: 'false', // no macOS notifications from tests
    },
  },
})
