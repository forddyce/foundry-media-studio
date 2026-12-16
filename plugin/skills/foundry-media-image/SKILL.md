---
name: foundry-media-image
description: Create or edit images with gpt-image models on Microsoft Foundry through the Foundry Media Studio MCP server — hero frames, end cards, thumbnails, exact-size reference frames for image-to-video. Use when the user asks for an image, key visual, poster frame, background, or edits to an existing image.
---

# Images with Foundry Media Studio

Tool: `generate_image(project_id, prompt, size, quality, model, count, reference_assets, mask_asset, label)`.

## Choosing options
| Need | model | quality | size |
|---|---|---|---|
| Quick exploration | `draft` (gpt-image-2.5-flare) | low | 1280x720 |
| Final 16:9 frame | `final` (gpt-image-2) | high | 1920x1088 (compose crops to 1080) |
| Vertical | `final` | high | 1088x1920 |
| Square | `final` | medium | 1024x1024 |

Sizes must be multiples of 16, ≤3840 per edge, aspect ratio between 1:3 and 3:1.

## Editing and references
- Pass `reference_assets` (asset ids or https URLs) to edit or keep a look consistent; the first is the canvas.
- Use `mask_asset` (PNG, transparent = regenerate) for local edits.
- For storyboard frames prefer the visualize flow (`visualize_storyboard` → `select_references`).

## Prompting rules
- Structure: subject → setting → composition/camera → lighting → palette → style → exclusions.
- Avoid real people, faces, celebrities, logos and trademarks.
- Leave clean negative space where titles will go, and add exact text later as `compose_video` overlays
  (models can misspell text, URLs and product names).
- Show the returned thumbnails and share links; keep asset ids for later steps.
