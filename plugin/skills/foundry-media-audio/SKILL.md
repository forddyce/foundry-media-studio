---
name: foundry-media-audio
description: Narration and sound design with Azure Speech text to speech (neural, HD and MAI-Voice voices) on Microsoft Foundry through the Foundry Media Studio MCP server — voice auditions, scripts timed to a target length, captions timing, and sound effects from video clips' native audio. Use when the user wants a voice-over, narration, voice options, or sound effects for a video.
---

# Audio with Foundry Media Studio

## Narration
- `list_voices(locale="en-US", contains="DragonHD")` to find voices; MAI voices use names like
  `en-US-Harper:MAI-Voice-2.1` (preview, expressive) and may not appear in the list.
- `synthesize_speech(project_id, text, voice, style, target_seconds, label)` returns the asset id, measured duration
  and speech segments (used by `compose_video` to time captions). `target_seconds` speeds the read up to +35%.
- Script length: ~2.2 words per second. For a 10 s ad aim for 16-18 words and `target_seconds` ≈ 8.5.
- Write for the ear: short sentences, numbers as words ("twenty-seven"), product names spelled the way they are said.
  Keep URLs on screen, not in the voice-over.

## Voice auditions (visualize step)
Render the same script with 2-3 contrasting voices (e.g. an MAI voice, an HD voice, a regional voice such as
`en-SG-LunaNeural`), label them (`audition-harper`, ...), share the links, and let the user pick.

## Sound effects and music
- Microsoft Foundry has no standalone sound-effect or music model. Sound effects come from the **native audio of
  video clips** (Kling v3 Pro, LTX 2.5): steer them with `start_video(..., sound_design="…")`.
- `get_video` extracts each clip's native audio as a stem; `compose_video` keeps clip audio under the narration
  (`sfx_gain_db` default -8 dB, sidechain-ducked when the voice speaks).
- Reuse any stem section as a hit or ambience: add it to `timeline.audio_tracks` with `trim_start`, `duration`,
  `start`, `gain_db`, `fade_in`/`fade_out` (e.g. a clip's lock-in crescendo as the end-card reveal, its low hum
  under the CTA) so stills and end cards are never silent.
- Music: only if the user supplies a licensed track URL — add it to `timeline.audio_tracks` with `gain_db` ≈ -16.
- Final mix is loudness-normalized to -14 LUFS (social/web standard).
