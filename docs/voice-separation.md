# Voice separation (in-person meetings)

In an in-person meeting one microphone hears everyone. Stenivo tells the
voices apart on this Mac and labels them **Speaker 1**, **Speaker 2**, … in
order of first appearance. It never guesses names: the user matches labels
to participants in **People**.

Decisions D10–D12 (PLAN §1): local engine, voiceprints never stored, in-person
meetings only (on by default; off in **Settings > Transcription**).

## How it works

1. **Voiceprints.** Each final line's audio gets a speaker embedding from
   3D-Speaker's CAM++ model (trained on VoxCeleb, English) run by
   [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0, ONNX
   Runtime, no PyTorch). The 30 MB model is downloaded only when the user asks
   (`POST /api/transcription/voices/prepare`), checked against a pinned
   SHA-256, into `<data>/models/speaker` (0700).
2. **Online grouping** (`stenivo.domain.speakers.SpeakerClusters`): a line
   joins the closest known voice when its cosine similarity is at least 0.3,
   otherwise it starts a new speaker. Audio shorter than 1 s may join a voice
   but never starts one.
3. **Splitting a line.** The silence segmenter ends a line after 1.2 s of
   silence, or after 0.5 s once the line has run 6 s, so a quick
   back-and-forth still arrives as lines holding several turns. Lines of 2.5 s or
   more are scanned in 1 s windows (0.5 s hop); one-window blips are smoothed
   away; where the voice changes, Whisper's word timings decide which words go
   to which side, and each part is saved as its own segment.
4. **End of meeting.** With everything heard, the voiceprints are re-grouped
   (a few nearest-centroid passes, then merging voices as similar as one
   person, then folding any "speaker" heard for under 3 s into the nearest).
   Changed labels are written back before the summary is written, and the
   live page reloads the transcript. Matches to participants for that source
   are cleared when labels moved, because a label may now mean someone else.
5. **How many people.** If the user says how many people will talk, a new
   voice may start more readily (similarity threshold 0.5) and the count caps
   the speakers; at the end voices merge down to that count only.

Interim (live, grey) lines stay labelled "Speaker": labelling them would cost
latency, and they are replaced within seconds.

**Fixing mistakes:** in **People**, "Same person as…" merges two labels
(`POST /api/meetings/{id}/speakers/merge`); a participant match on the merged
label carries over.

## Privacy

Voiceprints are biometric data. They live in memory only while the meeting
records and for the end-of-meeting pass, then `SpeakerSeparator.forget()`
drops them. They are never written to the database, disk or logs. Logs carry
counts only ("Speakers settled": number of speakers, lines relabelled).

## Accuracy

`uv run stenivo-speakers-check` builds a synthetic conversation with macOS
`say` (two voices taking turns, 28 lines, gaps 0.4–1.5 s so many turns merge
at the 1.2 s silence limit), runs it through the real segmenter, Whisper
`small` and the voice model, and scores it. Results on an Apple M2 Max:

| Voices | Words on the right speaker | Turn changes split |
|---|---|---|
| Daniel + Samantha (man, woman) | 99 % | 26 / 27 |
| Samantha + Junior (woman, child-like) | 99 % | 26 / 27 |
| Daniel + Samantha + Junior | 98 % | 25 / 27 |
| Fred + Ralph (two similar robotic male voices), user says 2 people | 99 % | 26 / 27 |
| One voice alone (Samantha) | 100 %, one speaker | — |

Before the soft line limit (lines ended only at a 1.2 s pause) two different
voices scored 100 % and 27 / 27, and Fred + Ralph without a count were heard
as one speaker (57 %). The missed turn change is now one that falls in a line
shorter than 2.5 s, which is not scanned for a change of voice.

The M9 acceptance bar (≥ 90 % of words, ≥ 80 % of turn changes split for two
different voices) is met. Very similar voices are the known weak spot; saying
how many people will talk fixes most of it. Real voices vary more than
synthetic ones, so the user's own in-person test is the real check.

Spike measurements (before building): 20 ms per voiceprint on the CPU
(real-time factor 0.011); same-voice similarity 0.35–0.65, different voices
0.1–0.25; 1 s windows picked the right voice 98–100 % of the time.

## Cost

1-hour in-person soak ([soak-test.md](soak-test.md)): CPU 27.7 % of one
core, memory flat, final-line latency median 1.65 s, p95 5.24 s (a split
line's first part waits for the rest of the line). Word timings make Whisper
slightly slower on final lines; voiceprints add about 20 ms per line plus
~15 ms per window on long lines.

## Limits

- Overlapping speech is given to one speaker.
- A voice heard for under 3 s in a whole meeting is folded into another.
- A resumed (interrupted) meeting numbers new voices after the existing ones;
  merge them in People if they are the same person.
- Calls ("Others" on system audio) are not split yet (D12); same machinery.
