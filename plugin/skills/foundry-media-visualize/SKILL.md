---
name: foundry-media-visualize
description: Visualize before generating — turn a creative idea into cheap draft frames, a labeled contact sheet the user picks from, voice auditions and an animatic preview, using the Foundry Media Studio MCP server. Use whenever the user wants to storyboard, previsualize, mock up, or "see options first" for an ad, promo video, B-roll or image set, and always before spending on video generation.
---

# Visualize (previz) with Foundry Media Studio

Video generation is billed per second, so lock the look and pacing with cheap previews first.
All tools below come from the `foundry-media-studio` MCP server.

## Steps
1. **Project** — reuse the user's `project_id`, or `create_project(title, brief)`.
2. **Scenes** — write 3-4 scenes as `{id, title, prompt}` plus one shared `style`.
   - Describe the frame (subject, composition, camera, lighting, palette). Do not ask the model to render words.
   - No real people, faces, celebrities or brand logos. Stylized 3D, isometric, or motion-graphics looks work best.
3. **Drafts** — `visualize_storyboard(project_id, scenes, variants=3, style, aspect_ratio)`.
   Show the returned contact sheet image (it is labeled S1-A, S1-B, ...). If the client cannot display images,
   share the contact sheet link.
4. **Pick (gate)** — ask the user to choose one label per scene with `ask_user` (or the client's equivalent).
   Offer "regenerate scene N with these notes" as an option; rerun `visualize_storyboard` for just that scene if asked.
   If you cannot ask mid-run (non-interactive runs such as Open Design or `copilot -p`), end your turn here with the
   contact sheet and the options, and continue when the user replies. The same applies to the voice and animatic
   gates: never call `start_video` in a run that has not seen the user's approval of the animatic.
5. **Lock references** — `select_references(project_id, storyboard_id, picks, final_size="1920x1080")`
   (use `1080x1920` for vertical). These `ref-...` ids feed `start_video(mode="image")` and `compose_video`.
6. **Voice auditions** — `synthesize_speech` the same script with 2-3 voices and `target_seconds`
   (see the foundry-media-audio skill). Share links; ask the user to pick a voice.
7. **Animatic (gate)** — `render_animatic(project_id, narration_asset, script, end_card_text)` and share the MP4 link.
   Ask the user to approve pacing or request changes before any video generation.

## Tips
- Keep drafts at `quality="low"`; they exist only to choose composition and style.
- Present choices with what differs (composition, palette, camera) so the user can decide quickly.
- Record the user's picks in your reply (e.g. "S1-B, S2-A, S3-C, voice Harper") so later steps reuse them.
