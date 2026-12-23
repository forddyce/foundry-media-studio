# Foundry Media Studio — produce a short ad

Goal: a {{duration}}-second {{aspect}} ad about **{{subject}}** for {{audience}}. Call to action: {{url}}.
All generation runs on Microsoft Foundry models through this MCP server. Work in this order and get the user's
choice at every **(pick)** gate — spend on video only after the visualize step is approved.

## 1. Brief, theme, and script
1. `create_project(title, brief)` → keep the `project_id`.
2. **Gate 1 — Art direction (`media://themes`):** present 2–3 distinct theme presets from `media://themes` (e.g.
   `photoreal_handheld_doc`, `editorial_mixed_media`, `clean_2d_motion`, `architectural_tilt_shift`,
   `cinematic_anamorphic`, `stylized_isometric_3d`) instead of defaulting to one repetitive look.
3. Write a narration script that fits the length: ~2.2 words per second minus ~1.5 s for the end card
   (10 s ≈ 17-18 words). Short sentences; one idea each. Put the URL on screen, not in the voice-over.
4. Write 3–6 scenes with **varied framing and lighting**:
   - Keep `medium_style` (or `theme`) consistent for brand cohesion, but specify per-scene `scene_lighting`
     (e.g., cool morning → neutral interior → afternoon sun → golden hour → twilight neon).
   - Set `shot_size` (`ECU`, `CU`, `MCU`, `MS`, `WIDE`, `AERIAL`), `camera_angle` (`eye_level`, `pov`, `low_angle`,
     `over_the_shoulder`, `top_down`), `camera_motion`, and `shot_type` (`character`, `landscape`, `architecture`,
     `product`, `title_card`, `callout`, `map`). Never repeat the same framing 3 times in a row.
   - Describe frames, not text. No real people, faces, celebrities or brand logos.

## 2. Visualize (cheap)
1. **Recurring hero? Lock visual reference first:** call `generate_character_sheet(project_id, character_description, theme=…)`
   to create a `chr-…` turnaround sheet instead of repeating outfit/prop descriptions in every prompt.
2. `visualize_storyboard(project_id, scenes, variants=3, theme=…, medium_style=…, character_reference=…)` → contact
   sheet with labels S1-A, S1-B…, framing/continuity checks, and per-scene `recommended_model` routing.
   Show the contact sheet image. **(pick)** one label per scene.
3. `select_references(project_id, storyboard_id, picks, character_reference=…)` → `ref-…` frames at the exact final size.
4. Voice auditions: `synthesize_speech` the script with 2–3 voices using `target_seconds`. Share links. **(pick)** a voice.
5. `render_animatic(project_id, narration_asset, script, end_card_text, pacing="dynamic")` → preview MP4 with varied
   shot rhythm, Ken Burns motion, captions and the chosen voice. **(pick)** approve pacing or adjust scenes/durations.

## 3. Generate B-roll (route models by shot type)
1. **Route by `shot_type`** instead of sending every scene to one model:
   - `character` / `action` → `kling-v3-pro` (best acting & native SFX)
   - `landscape` / `architecture` → `ltx-pro` (clean environments at lower cost)
   - `product` → `minimax-h3-max` (reference-faithful motion)
   - `title_card` / `callout` / `map` → skip paid video and use `kind: "motion_card"` directly in `compose_video` ($0!)
1. Motion test (optional): `start_video(model="ltx-fast", mode="image", image=<ref id>, duration=6, resolution="720p")`.
2. Finals: generate 4–5 s clips (`start_video(model="kling-v3-pro" | "ltx-pro", mode="image", image=<ref id>, duration=5, camera_motion=…, sound_design=…)`) so `compose_video` can auto-trim frozen I2V ramp-up frames and cut directly into motion. Chain `end_image` where supported for seamless transitions.
   `sound_design` steers the clip's native audio — e.g. "soft whoosh as blocks snap together, subtle digital chimes,
   low synth ambience, no dialogue, no music". This native audio becomes the sound-effects bed.
3. `get_video(project_id, job_id, wait_seconds=120)` until COMPLETED (usually 1–5 min). Review posters/links.
   **(pick)** keep, regenerate, or fall back to the still with Ken Burns motion.

## 4. Compose
`compose_video(project_id, timeline)` — see `media://catalog` → `timeline_schema`.
- **Fluid motion & pacing:** use strict CFR (`fps: 24` or `30`), `auto_trim_lead_in: true`, and **varied shot durations** (e.g., 3.0 s opener → 1.4 s energy beat → 2.4 s proof → 3.0 s end card) instead of flat equal cuts.
- **Transitions & speed:** upgrade plain crossfades with `transition_type` (`whip_left`, `whip_right`, `wipeleft`, `smoothright`, `dissolve`, `fade`) and optional subtle `speed_ramp` (`ramp_in` / `ramp_out` / `ease`).
- **Audio flow & music:** enable J-cuts (`j_cut_seconds: 0.35`, or per-segment `audio_lead_in` / `audio_tail_out`), optional `transition_sfx: true` whooshes, and an optional user-supplied `music` bed (`{asset, gain_db: -16, duck: true, align_cuts_to_beats: true}`).
- **Overlays & narration:** short `label` chips (`align: left`, ≤22 chars) per shot; end card `cta` (`position: 0.2`) + `url` (`position: 0.33`) over the last ~3 s; narration `{asset: aud-…, start: 0.3, captions: true}`; `sfx_gain_db: -8`, `loudness_lufs: -14`.

## 5. QA before delivery
- Duration within ±0.1 s of target; narration ends ≥0.5 s before the end.
- Captions readable and in sync; URL and product names spelled exactly.
- No logos, faces or garbled text in frames; SFX audible but under the voice.
- Deliver the MP4 + SRT links and offer a 9:16 cut (re-run select_references at 1080x1920 and compose).
