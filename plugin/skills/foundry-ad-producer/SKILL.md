---
name: foundry-ad-producer
description: Produce a short ad or promo video end to end with the Foundry Media Studio MCP server — brief, script, storyboard, visualize and pick, B-roll with sound effects, narration, captions, end card with exact URL, final compose and QA. Use when the user asks for an advertising video, promo, teaser, trailer or social video for a product, event or workshop.
---

# Ad producer (Foundry Media Studio)

Uses the MCP tools of `foundry-media-studio` and the skills foundry-media-visualize, -image, -video and -audio.
Call the `get_guide` tool once per session for the latest workflow, model limits and the `compose_video` timeline
schema (the same content as the `media://guide` and `media://catalog` resources, for clients that only expose tools).
Inside an Open Design project, produce every image, clip and narration with these tools, not `od media generate`,
and download the finals into the project folder.

## 1. Brief & Theme (Gate 1)
Confirm or infer: subject, audience, single message, call to action + URL, length (default 10 s),
aspect ratio (default 16:9), tone, brand constraints. Read `media://themes` (or `get_guide`) and offer 2–3 contrasting
theme presets (`photoreal_handheld_doc`, `editorial_mixed_media`, `clean_2d_motion`, `architectural_tilt_shift`,
`cinematic_anamorphic`, `stylized_isometric_3d`) so every project gets a distinct art direction.
If a URL is given, read it to extract facts. Call `create_project(title, brief)`.

## 2. Script and shots
- Narration ≈ 2.2 words/s, ending ~1.5 s before the end (10 s ≈ 17-18 words). Facts only from the brief/URL.
- **Vary shot pacing** instead of flat equal cuts: e.g., longer establishing shot (~3.0 s), punchier energy cuts (1.2–1.8 s), strong hero/end-card beat (~2.5–3.2 s).
- **Split `medium_style` from `scene_lighting`:** keep the visual medium cohesive via `theme`/`medium_style`, but vary `scene_lighting` per shot (e.g. cool morning → neutral interior → warm golden hour → night neon).
- **Enforce framing & motion diversity:** specify `shot_size` (`ECU`, `CU`, `MCU`, `MS`, `WIDE`, `AERIAL`), `camera_angle` (`eye_level`, `pov`, `low_angle`, `over_the_shoulder`, `top_down`), `camera_motion`, and `shot_type` per scene. Fix any `diversity_warnings` or `continuity_warnings` returned by `visualize_storyboard`.
- **Recurring character?** Call `generate_character_sheet(...)` first and pass its `chr-…` id as `character_reference` into `visualize_storyboard` and `select_references`.
- On-screen text, maps, and callouts: use deterministic `kind: "motion_card"` segments (`title_card`, `callout`, `map`) and `compose_video` overlays ($0 AI video cost, crisp typography).

## 3. Visualize and approve (cheap)
Follow foundry-media-visualize: theme pick → optional `generate_character_sheet` → contact sheet → user picks → `select_references` → voice auditions → animatic (dynamic pacing) → approval.

## 4. Generate (route models by `shot_type`)
- Route each shot to the best model (`character`/`action` → `kling-v3-pro`, `landscape`/`architecture` → `ltx-pro`, `product` → `minimax-h3-max`, `title_card`/`callout`/`map` → deterministic `motion_card` in `compose_video`).
- Generate 4–5 s clips (`start_video(mode="image", image=<ref>, model=…, duration=5, camera_motion=…, sound_design=…)`) so `compose_video` can auto-trim frozen I2V ramp-up frames (`auto_trim_lead_in: true`) and enter every cut already in motion. Use `end_image` to chain shots smoothly where supported.
- End card / maps / stat slates: use `kind: "motion_card"` or picked still (Ken Burns) — no video cost.
- Final narration: `synthesize_speech(text, voice=<picked>, target_seconds≈length-1.5)`.

## 5. Compose
`compose_video(project_id, timeline)` with:
- strict constant `fps: 24` (or `30`), `auto_trim_lead_in: true`, varied segment durations, directional transitions (`transition_type`: `whip_left`, `whip_right`, `wipeleft`, `smoothright`, `dissolve`, `fade`), optional subtle `speed_ramp` (`ramp_in` / `ramp_out` / `ease`)
- J-cuts & L-cuts: set `j_cut_seconds: 0.35` (or per-segment `audio_lead_in` / `audio_tail_out`) and optional `transition_sfx: true` for subtle whooshes
- optional `music`: `{asset, gain_db: -16, duck: true, align_cuts_to_beats: true}` when the user supplies a licensed music track
- overlays: short `label` chips (`align: left`) per shot; `cta` (`position: 0.2`) + `url` (`position: 0.33`) over the last ~3 s
- narration `{asset, start: 0.3, captions: true}`; clips `keep_audio: true`; `sfx_gain_db: -8`; `loudness_lufs: -14`
- `audio_tracks`: a clip stem's best moment as the end-card hit plus a quiet ambience bed (see foundry-media-audio)

## 6. QA and delivery
Check duration (±0.1 s), captions in sync, exact spelling of names/URL, no logos/faces/garbled text, SFX audible
under the voice. Share the MP4 + SRT links and offer a 9:16 version.
