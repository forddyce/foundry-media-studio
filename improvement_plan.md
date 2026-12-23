# Foundry Media Studio — Improvement Plan

This document summarizes actionable upgrades for cloning and improving **Foundry Media Studio**, targeting two main issues observed in the sample output: **choppy motion/pacing** and **repetitive visual themes**.

---

## 1. Fixing Choppiness (Motion & Editing Pipeline)

The sample workflow generates isolated 3-second image-to-video (I2V) clips, trims each to an identical 1.95s, and stitches them with basic cuts/crossfades. To make edits feel fluid and cinematic:

- **Auto-trim I2V ramp-up frames:** I2V models often spend the first 0.3–0.5s accelerating from a frozen keyframe. Generate slightly longer clips (4–5s) or use an optical-flow / frame-diff check in Python to automatically trim static lead-in frames so every cut enters *already in motion*.
- **Vary shot pacing:** Replace uniform 1.95s durations with dynamic shot rhythms in `foundry-ad-producer` and `compose_video` (e.g., 3.0s establishing shots, 1.0–1.5s energy cuts, 2.5s hero beats).
- **Normalize FPS & upgrade transitions:** Force a strict constant frame rate (24 fps or 30 fps) on all intermediate clips in `src/media_mcp/compose` to prevent concatenation micro-stutter. Upgrade plain crossfades to FFmpeg `xfade` directional wipes, whip-pan blurs, or subtle `setpts` speed ramps.
- **Enforce camera-motion continuity:** Add a `camera_motion` field (`dolly_in`, `pan_right`, `track_forward`, `static`) to the shot list so adjacent clips flow naturally instead of colliding. Chain start/end keyframes where the video model supports it.
- **Add J-cuts, L-cuts, and a music bed:** Overlap incoming ambient SFX stems by 0.3–0.5s before visual cuts (J-cuts), add subtle transition whooshes, and support an optional user-supplied music track with server-side beat alignment and audio ducking.

---

## 2. Breaking Visual Sameness (Theme & Framing Diversity)

Passing a single shared `style` string with fixed lighting (e.g., *"warm golden-hour, game-render look"*) across every scene causes every shot to look identical.

- **Split `medium_style` from `scene_lighting`:** Keep the visual medium consistent for brand cohesion, but require per-scene lighting, time-of-day, and color palette fields (e.g., cool morning airport → neutral-blue office → bright afternoon street → golden-hour rooftop → neon night skyline).
- **Add a curated theme preset library:** Expose a `media://themes` resource (and skill options at Gate 1) with distinct art directions—such as *Photorealistic Handheld Documentary*, *Editorial Mixed-Media Collage*, *Clean 2D Motion Graphics*, *Architectural Tilt-Shift*, and *Cinematic Anamorphic*.
- **Enforce shot-scale & camera-angle variety:** Require `shot_size` (`ECU`, `CU`, `MCU`, `WIDE`, `AERIAL`) and `camera_angle` (`POV`, `low-angle`, `over-the-shoulder`, `top-down`) per scene, with a lightweight validator flagging more than two consecutive identical framings.
- **Use visual character references:** Instead of repeating outfit/prop descriptions in every prompt, generate a locked character turnaround sheet first and pass it as an image reference into `select_references`.
- **Route models & motion graphics by shot type:** Leverage all deployed models instead of sending everything to Kling—use Kling for character acting, LTX Pro for landscapes/architecture, and deterministic motion graphics (Remotion, Manim, or FFmpeg overlays) for maps, title slates, and UI callouts.

---

## 3. High-Leverage Engineering Upgrades

| Repo Area | Current Bottleneck | Recommended Upgrade |
|---|---|---|
| `src/media_mcp/` (video jobs) | Rate limits force sequential job submission and manual `get_video` polling | Add a `start_video_batch` worker using the provisioned Azure Storage Queue with exponential backoff and configurable concurrency |
| `src/media_mcp/` (compose) | Beat-locked animatics and bar-synced cuts require local FFmpeg fallback | Move beat detection (`librosa` or FFmpeg onset timestamps), J/L-cut audio overlaps, and music-bed ducking into `compose_video` |
| `src/media_mcp/` (QA gate) | Frozen lead-ins or visual glitches slip into final assembly | Add an automated frame-diff check for dead lead-in trimming plus an optional vision-model QC pass before final render |
| `infra/main.bicep` | Idle cost is ~$19.84/mo (mostly Private Endpoints); 2,048 MB RAM slows FFmpeg | Add a `devMode` parameter to skip private endpoints for personal forks (~$1–3/mo idle) and bump `instanceMemoryMB` to `4096` |