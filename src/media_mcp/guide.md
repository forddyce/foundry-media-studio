# Foundry Media Studio — produce a short ad

Goal: a {{duration}}-second {{aspect}} ad about **{{subject}}** for {{audience}}. Call to action: {{url}}.
All generation runs on Microsoft Foundry models through this MCP server. Work in this order and get the user's
choice at every **(pick)** gate — spend on video only after the visualize step is approved.

## 1. Brief and script
1. `create_project(title, brief)` → keep the `project_id`.
2. Write a narration script that fits the length: ~2.2 words per second minus ~1.5 s for the end card
   (10 s ≈ 17-18 words). Short sentences; one idea each. Put the URL on screen, not in the voice-over.
3. Write 3–4 scenes (`id`, `title`, `prompt`) plus one shared `style`. Describe frames, not text.
   No real people, faces, celebrities or brand logos (models reject or garble them); stylized 3D, isometric or
   motion-graphics looks work best.

## 2. Visualize (cheap)
1. `visualize_storyboard(project_id, scenes, variants=3, style)` → contact sheet with labels S1-A, S1-B…
   Show the contact sheet image. **(pick)** one label per scene.
2. `select_references(project_id, storyboard_id, picks)` → `ref-…` frames at the exact final size.
3. Voice auditions: `synthesize_speech` the script with 2–3 voices (e.g. `en-US-Harper:MAI-Voice-2.1`,
   an HD voice from `list_voices(contains="DragonHD")`, a regional voice) using `target_seconds`.
   Share the links. **(pick)** a voice.
4. `render_animatic(project_id, narration_asset, script, end_card_text)` → preview MP4 with Ken Burns motion,
   captions and the chosen voice. **(pick)** approve pacing or adjust scenes/durations.

## 3. Generate B-roll (costs per second)
1. Motion test (optional): `start_video(model="ltx-fast", mode="image", image=<ref id>, duration=6, resolution="720p")`.
2. Finals: `start_video(model="kling-v3-pro" | "ltx-pro", mode="image", image=<ref id>, duration=…, sound_design=…)`.
   `sound_design` steers the clip's native audio — e.g. "soft whoosh as blocks snap together, subtle digital chimes,
   low synth ambience, no dialogue, no music". This native audio becomes the sound-effects bed.
3. `get_video(project_id, job_id, wait_seconds=120)` until COMPLETED (usually 1–5 min). Review posters/links.
   **(pick)** keep, regenerate, or fall back to the still with Ken Burns motion.

## 4. Compose
`compose_video(project_id, timeline)` — see `media://catalog` → `timeline_schema`. Typical 10 s ad:
- segments: clip 1 (≈3.6 s, transition 0.4) → clip 2 (≈3.6 s, transition 0.4) → end-card still (≈3.6 s, motion zoom_in)
- overlays: short `label` chips (`align: left`, ≤22 chars) per shot; end card `cta` text (`position: 0.2`) + `url`
  text (`position: 0.33`) over the last ~3 s (exact text, never model-rendered)
- narration: `{asset: aud-…, start: 0.3, captions: true}`; clips keep native audio (`keep_audio: true`), ducked under the voice
- `audio_tracks`: reuse SFX stem sections (`trim_start`, `duration`) as an end-card hit and a low ambience bed
- `sfx_gain_db: -8`, `loudness_lufs: -14`

## 5. QA before delivery
- Duration within ±0.1 s of target; narration ends ≥0.5 s before the end.
- Captions readable and in sync; URL and product names spelled exactly.
- No logos, faces or garbled text in frames; SFX audible but under the voice.
- Deliver the MP4 + SRT links and offer a 9:16 cut (re-run select_references at 1080x1920 and compose).
