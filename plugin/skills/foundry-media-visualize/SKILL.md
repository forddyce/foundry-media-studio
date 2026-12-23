---
name: foundry-media-visualize
description: Visualize before generating — turn a creative idea into cheap draft frames, a labeled contact sheet the user picks from, voice auditions and an animatic preview, using the Foundry Media Studio MCP server. Use whenever the user wants to storyboard, previsualize, mock up, or "see options first" for an ad, promo video, B-roll or image set, and always before spending on video generation.
---

# Visualize (previz) with Foundry Media Studio

Video generation is billed per second, so lock the look and pacing with cheap previews first.
All tools below come from the `foundry-media-studio` MCP server.

## Steps
1. **Project & Theme** — reuse the user's `project_id`, or `create_project(title, brief)`. Pick a `theme` preset from
   `media://themes` (or define `medium_style` separately from per-scene lighting).
2. **Optional character sheet** — if a recurring character appears across scenes, call
   `generate_character_sheet(project_id, character_description, theme=…)` first to get a `chr-…` visual reference.
3. **Scenes** — write 3–6 scenes as `{id, title, prompt, scene_lighting, shot_size, camera_angle, camera_motion, shot_type}`.
   - Vary `scene_lighting`, `shot_size` (`ECU`, `CU`, `MCU`, `MS`, `WIDE`, `AERIAL`), and `camera_angle` (`eye_level`,
     `pov`, `low_angle`, `over_the_shoulder`, `top_down`) across scenes — avoid repeating identical framing 3× in a row.
   - Describe the frame, not text. No real people, faces, celebrities or brand logos.
4. **Drafts** — `visualize_storyboard(project_id, scenes, variants=3, theme=…, medium_style=…, character_reference=…, aspect_ratio)`.
   Check `diversity_warnings` / `continuity_warnings` and `recommended_model` per scene. Show the contact sheet image.
5. **Pick (gate)** — ask the user to choose one label per scene with `ask_user` (or the client's equivalent).
   Offer "regenerate scene N with these notes" as an option; rerun `visualize_storyboard` for just that scene if asked.
   If you cannot ask mid-run (non-interactive runs such as Open Design or `copilot -p`), end your turn here with the
   contact sheet and the options, and continue when the user replies. The same applies to the voice and animatic
   gates: never call `start_video` in a run that has not seen the user's approval of the animatic.
6. **Lock references** — `select_references(project_id, storyboard_id, picks, final_size="1920x1080", character_reference=…)`
   (use `1080x1920` for vertical). These `ref-...` ids feed `start_video(mode="image")` and `compose_video`.
7. **Voice auditions** — `synthesize_speech` the same script with 2-3 voices and `target_seconds`
   (see the foundry-media-audio skill). Share links; ask the user to pick a voice.
8. **Animatic (gate)** — `render_animatic(project_id, narration_asset, script, end_card_text, pacing="dynamic")` and share the MP4 link.
   Ask the user to approve pacing or request changes before any video generation.

## Tips
- Keep drafts at `quality="low"`; they exist only to choose composition and style.
- Present choices with what differs (composition, palette, camera) so the user can decide quickly.
- Record the user's picks in your reply (e.g. "S1-B, S2-A, S3-C, voice Harper") so later steps reuse them.
