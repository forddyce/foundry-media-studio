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

## 1. Brief
Confirm or infer: subject, audience, single message, call to action + URL, length (default 10 s),
aspect ratio (default 16:9), tone, brand constraints. If a URL is given, read it to extract facts (names, numbers).
`create_project(title, brief)`.

## 2. Script and shots
- Narration ≈ 2.2 words/s, ending ~1.5 s before the end (10 s ≈ 17-18 words). Facts only from the brief/URL.
- 3 shots for 10 s: hook (≈3.4 s) → proof/value (≈3.4 s) → end card (≈3.5 s).
- On-screen text: title on shot 1, CTA + exact URL on the end card (rendered by `compose_video`, never by a model).

## 3. Visualize and approve (cheap)
Follow foundry-media-visualize: contact sheet → user picks → `select_references` → voice auditions → animatic → approval.

## 4. Generate
- Shots 1-2: `start_video(mode="image", image=<ref>, model="kling-v3-pro" or "ltx-pro", duration=5, sound_design=…)`;
  optionally test with `ltx-fast` at 720p first. Poll `get_video`.
- End card: use the picked still (Ken Burns) — no video cost.
- Final narration: `synthesize_speech(text, voice=<picked>, target_seconds≈length-1.5)`.

## 5. Compose
`compose_video(project_id, timeline)` with:
- segments: clip1 (transition 0.4) → clip2 (transition 0.4) → end-card still (`motion: zoom_in`)
- overlays: short `label` chips (`align: left`) per shot; `cta` (`position: 0.2`) + `url` (`position: 0.33`) over the last ~3 s
- narration `{asset, start: 0.3, captions: true}`; clips `keep_audio: true`; `sfx_gain_db: -8`; `loudness_lufs: -14`
- `audio_tracks`: a clip stem's best moment as the end-card hit plus a quiet ambience bed (see foundry-media-audio)

## 6. QA and delivery
Check duration (±0.1 s), captions in sync, exact spelling of names/URL, no logos/faces/garbled text, SFX audible
under the voice. Share the MP4 + SRT links and offer a 9:16 version.
