import { vi } from 'vitest'

type Handler = (init: RequestInit | undefined, url: string) => unknown

/** Route fetch() by "METHOD /path" prefix; unmatched calls fail the test loudly. */
export function mockApi(routes: Record<string, Handler | object>) {
  const calls: { method: string; url: string; body: unknown }[] = []
  const spy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined
    calls.push({ method, url, body })
    const key = Object.keys(routes)
      .filter((k) => {
        const [m, path] = k.split(' ')
        return m === method && url.startsWith(`/api${path}`)
      })
      .sort((a, b) => b.length - a.length)[0]
    if (!key) throw new Error(`Unmocked request: ${method} ${url}`)
    const route = routes[key]
    const data = typeof route === 'function' ? (route as Handler)(init, url) : route
    return data instanceof Response ? data : Response.json(data)
  })
  return { spy, calls }
}

export const APP_INFO = {
  name: 'Stenivo',
  version: '0.1.0',
  processing: {
    transcription_provider: 'local',
    transcription_is_local: true,
    llm_provider: 'anthropic',
    llm_is_local: false,
  },
}

export const DEVICES = {
  devices: [
    {
      index: 0,
      name: 'Built-in Mic',
      input_channels: 1,
      is_default: true,
      suggested_for_system: false,
    },
    {
      index: 3,
      name: 'BlackHole 2ch',
      input_channels: 2,
      is_default: false,
      suggested_for_system: true,
    },
  ],
  default_mic: 'Built-in Mic',
  suggested_system: 'BlackHole 2ch',
}

export const SETTINGS = {
  values: {
    mic_device_name: null,
    system_device_name: null,
    system_device_hint: 'blackhole',
    audio_app: null as { bundle_id: string; name: string } | null,
    echo_gate_seconds: 0.5,
    stt_provider: 'local',
    whisper_model: 'base',
    voice_separation: true,
    terms: [] as string[],
    llm_provider: 'anthropic',
    incremental_model: 'claude-opus-5-5',
    final_model: 'claude-opus-5-5',
    notes_interval_seconds: 90,
    notes_min_new_words: 150,
    default_template_id: 'general',
    keep_raw_audio: false,
    audio_retention_days: 7,
    meeting_retention_days: null,
    end_detection: true,
    end_silence_minutes: 10,
    end_countdown_minutes: 2,
    find_topics: true,
    calendar_enabled: false,
    calendar_ids: [] as string[],
    start_reminders: true,
    reminder_lead_minutes: 1,
    mcp_enabled: false,
    mcp_transcripts: false,
    ollama_url: 'http://127.0.0.1:11434',
    ollama_incremental_model: '',
    ollama_final_model: '',
    theme: 'system',
  },
  locked: [] as string[],
}

export const RETENTION = {
  last_run_at: null,
  audio_files_deleted: 0,
  meetings_deleted: 0,
  next_run_at: null,
}

export const GENERAL = {
  id: 'general',
  name: 'General meeting',
  description: 'Summary, decisions, action items.',
  is_builtin: true,
  version: 1,
  definition: {
    summary_guidance: 'A short executive summary.',
    sections: [
      { kind: 'decision', title: 'Decisions', guidance: 'Only explicit decisions.' },
      { kind: 'action_item', title: 'Action items', guidance: '' },
    ],
  },
}

const ACTION = 'Owner and due date only when explicitly stated.'

export const TEMPLATES = [
  {
    id: 'general',
    name: 'General meeting',
    description: 'Everything.',
    is_builtin: true,
    version: 1,
    definition: {
      summary_guidance: 'A short executive summary.',
      sections: [
        { kind: 'discussion_point', title: 'Key discussion points', guidance: '' },
        { kind: 'action_item', title: 'Action items', guidance: ACTION },
      ],
    },
  },
  {
    id: 'job_interview',
    name: 'Job interview',
    description: 'Strengths and concerns.',
    is_builtin: true,
    version: 1,
    definition: {
      summary_guidance: 'Give no hiring verdict.',
      sections: [
        { kind: 'discussion_point', title: 'Strengths shown', guidance: '' },
        { kind: 'risk', title: 'Concerns', guidance: '' },
      ],
    },
  },
  {
    id: 'standup',
    name: 'Stand-up',
    description: 'Progress and blockers.',
    is_builtin: true,
    version: 1,
    definition: {
      summary_guidance: 'Keep it brief.',
      sections: [
        { kind: 'discussion_point', title: 'Yesterday / today', guidance: '' },
        { kind: 'risk', title: 'Blockers', guidance: 'What blocks people.' },
      ],
    },
  },
]

export const TOPIC_LIST = {
  topics: [
    {
      id: 3,
      name: 'Pricing change',
      description: 'Moving to per-seat pricing.',
      meetings: 2,
      last_date: '2026-12-16T10:00:00Z',
    },
  ],
  hidden: 1,
  untagged: 0,
  failed: [],
  backfill: { running: false, done: 0, total: 0, failed: 0, stopped: false, message: null },
}

export const UPCOMING = {
  events: [
    {
      id: 'sync@1',
      calendar_id: 'work',
      title: 'Zephyrcast weekly sync',
      start: '2026-12-19T17:50:00Z',
      end: '2026-12-19T18:20:00Z',
      day: 'now',
      attendees: [
        { name: 'Ada Park', email: 'ada@example.com', me: false },
        { name: 'Ravi Shah', email: 'ravi@example.com', me: false },
        { name: 'Me', email: null, me: true },
      ],
      join_url: 'https://zoom.us/j/5550100?pwd=demo',
    },
    {
      id: 'pricing@2',
      calendar_id: 'work',
      title: 'Pricing review',
      start: '2026-12-20T18:00:00Z',
      end: '2026-12-20T18:45:00Z',
      day: 'tomorrow',
      attendees: [{ name: 'Mina Okafor', email: 'mina@example.com', me: false }],
      join_url: null,
    },
  ],
  reason: null,
}
