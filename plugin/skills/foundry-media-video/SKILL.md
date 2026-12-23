---
name: foundry-media-video
description: Generate video clips and B-roll with sound effects on Microsoft Foundry (fal models LTX 2.5, Kling v3 Pro, MiniMax H3) through the Foundry Media Studio MCP server — text-to-video, image-to-video from picked reference frames, async job handling and native audio for SFX. Use when the user wants B-roll, a clip, motion from a still, or a video with sound effects.
---

# Video and B-roll with Foundry Media Studio

Tools: `start_video(...)` → `get_video(project_id, job_id, wait_seconds)`. Generation is asynchronous (1-5 min)
and billed per second, so visualize first (foundry-media-visualize) and confirm before spending.

## Model choice (route by `shot_type`)
| Model | Best for (`shot_type`) | Durations | Audio |
|---|---|---|---|
| `kling-v3-pro` | `character`, `action`, hero acting | 3-15 s | native SFX/ambience |
| `ltx-pro` | `landscape`, `architecture`, aerial sweeps | 6, 8, 10 s | synchronized |
| `minimax-h3-max` | `product`, reference-guided variations | 1-15 s | via references only |
| `ltx-fast` | `abstract`, cheap motion tests, previz | 6-20 s | synchronized |
| `motion_card` (in `compose_video`) | `title_card`, `callout`, `map` | any | $0 deterministic render |

Call `get_guide` (or read `media://catalog`) for current limits. Use `resolution="720p"` for tests, `1080p` for finals.

## Recipes
- **Animate a picked frame:** `start_video(project_id, prompt, model="kling-v3-pro", mode="image", image="ref-…", duration=5, sound_design=…)`.
- **Pure B-roll:** `start_video(project_id, prompt, model="ltx-fast", mode="text", duration=6, resolution="720p")`.
- **Sound effects:** keep `generate_audio=true` and describe cues in `sound_design`, e.g.
  "soft whoosh as blocks snap together, subtle digital chimes, low synth ambience, no dialogue, no music".
  `get_video` stores the clip's native audio as a separate stem; `compose_video` keeps it under the narration.
- Then `get_video(project_id, job_id, wait_seconds=120)`; repeat while it reports IN_QUEUE/IN_PROGRESS.

## Prompting rules
- One shot per clip: subject, action, camera move ("slow dolly in", "orbit"), lighting, mood, pacing.
- No real people, faces, logos or on-screen text; text belongs in compose overlays.
- Share the poster thumbnail and link; ask the user to keep, regenerate, or fall back to the still with Ken Burns.
- Respect the daily video budget reported by `start_video`.
