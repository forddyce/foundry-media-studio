# VA's Week Across Six Southeast Asian Cities — Live Production Demo

This folder captures a complete, real-world end-to-end run of the upgraded **Foundry Media Studio** hybrid local pipeline on `fal.ai`, benchmarked against a 12-bar (`1.95s`/bar, `23.40s`, `1080×1920`) vertical montage reference.

## Creative Brief & Inputs
- **Prompt:** 20–23s vertical `9:16` stylized 3D/game-render montage of a Virtual Assistant's week across six Southeast Asian cities (**Singapore → Kuala Lumpur → Bangkok → Ho Chi Minh City → Manila → Jakarta**): Departure, five city hops, Client POC, Executive Demo, VA Workshop, Rooftop Networking, Airport Return, and a 6-city Map End Card. One recurring cartoon hero stylized from a real photo (`tania.webp`) carrying the same bright red woman's shoulder purse and royal blue lanyard, cut one bar per scene to a music track.
- **Inputs imported locally via `import_asset`:**
  - `tania.webp` (`980×1401` RGBA WebP) → normalized PNG `ref-ae29bf86`
  - Audio extracted from reference `test.mp4` (`23.40s`, `1.95s`/bar rhythm) → `aud-c002a23b`
- **Project ID:** `va-week-sea-montage-3dd47c`
- **Providers used:** `storage=local`, `images=fal` (`fal-ai/flux-pro/kontext`), `video=fal` (`kling-v3-pro` + `ltx-2.3/image-to-video/fast`)

---

## What We Did Step-by-Step

1. **Locked Cartoon Character Turnaround Sheet (`generate_character_sheet` with `source_reference`):**
   - Stylized `tania.webp` (`ref-ae29bf86`) into a 3-view 3D/game-render character sheet (`chr-ed05ff3b`, `1536×864`) locking her likeness, bright red structured woman's purse, and royal blue lanyard.
2. **Visualize-First Contact Sheets (`visualize_storyboard`, `9:16`, 2 variants/scene):**
   - Generated **Contact Sheet 1** (`sb-d631ef11`: `S1` Departure + `S2`–`S6` five city hops; 0 diversity/continuity warnings) and **Contact Sheet 2** (`sb-e5661a86`: `S7` Client POC Jakarta, `S8` Exec Demo, `S9` VA Workshop, `S10` Rooftop Networking, `S11` Airport Return) with varied `shot_size`, `camera_angle`, `camera_motion`, and lighting progression.
   - Rendered a `$0` deterministic preview of **Scene 12** (`scene12_map_end_card_preview.png`, `card_style="map"`).
3. **Human Pick Gate & Targeted Color-Scheme Refinement:**
   - Locked user picks (`S1-A, S2-B, S3-A, S4-B, S5-B, S6-A, S7-A, S8-B, S9-A, S10-A, S11-A`).
   - Refined **only `S10-A` and `S11-A`** on `fal.ai` after user feedback that heavy golden-hour orange didn't fit late-night rooftop networking or evening airport departure — shifting `S10-A` (`ref-7831c25b`) to cool blue-hour twilight with practical string lights and `S11-A` (`ref-59845e15`) to crisp modern evening airport LED lighting.
4. **Beat-Synced Previz Animatic (`compose_video` draft, `$0` extra API cost):**
   - Rendered a `720×1280 @ 24.0 fps` animatic (`va_week_sea_beat_synced_animatic.mp4`, `23.40s`) locking exact `1.95s` one-bar cut points (`0.00, 1.95, 3.90, ..., 21.45`) against the music track before spending on video generation.
5. **Balanced Shot-Type Video Generation (`start_video_batch`):**
   - Routed **5 hero character scenes** (`S1`, `S2`, `S8`, `S9`, `S10`) to **`kling-v3-pro`** (`4s`, `generate_audio=False`, `1080×1920`).
   - Routed **6 fast city/detail hops** (`S3`, `S4`, `S5`, `S6`, `S7`, `S11`) to **`ltx-fast`** (`fal-ai/ltx-2.3/image-to-video/fast`, `6s`, `generate_audio=False`, `1080×1920`).
   - Kept **Scene 12 Map End Card** deterministic (`$0` video cost).
6. **Final Upgraded Composition (`compose_video`) + Automated QA (`qa_check`):**
   - Rendered `va_week_sea_final_9x16_24fps.mp4` (`1080×1920`, strict **`24.0 fps` CFR**, `23.40s`, `-14 LUFS`) with directional `xfade` transitions (`whip_right`, `smoothleft`, `whip_left`, `smoothright`, `dissolve`, `fadeblack`), subtle `speed_ramp` accents, left-aligned location label chips, and exact `1.95s` bar cuts.
   - **`auto_trim_lead_in` in action:** automatically detected and trimmed frozen I2V ramp-up frames on `S3` Kuala Lumpur (`0.8s`), `S4` Bangkok (`0.7s`), and `S5` Ho Chi Minh City (`0.1s`) so every beat entered already in motion.
   - **Automated `qa_check` passed with 0 issues:** `static_lead_in_s: 0.0`, `max_freeze_s: 0.4`, `black_frame_ratio: 0.0`, `mean_volume_db: -17.1`.

---

## Measured Cost & Generation Time

- **Actual `fal.ai` spend:** **`$5.44`** (`$10.00` → `$4.56` remaining), with virtually zero waste (`~$0.04` from one CDN-timeout draft retry; rejected 404/403 calls billed `$0.00`):
  - **Images (`fal-ai/flux-pro/kontext`):** 1 character sheet + 22 storyboard drafts + 1 CDN-retry draft + 2 color-fix edits = **26 images** (`~$1.00–$1.04`)
  - **Hero video (`fal-ai/kling-video/v3/pro/image-to-video`, `generate_audio=False`):** **5 clips × 4s = 20s** (`~$3.00–$3.36`)
  - **Fast city/detail video (`fal-ai/ltx-2.3/image-to-video/fast`, `1080p`, `generate_audio=False`):** **6 clips × 6s = 36s** (`~$1.08–$1.44`)
  - **Local compute (FFmpeg animatic, `1080×1920` compose, Scene 12 Map End Card, `qa_check`):** **`$0.00`**
- **Clean single-video wall-clock time:** **`~8–10 minutes`** of compute (`~20s` character sheet + `~3–4 min` storyboard drafts + `~1 min` refinements/animatic + `~3.5–4.5 min` 11-clip concurrent video batch + `~30s` final compose & QA), or **~12–15 minutes** including human review gates.
- **For a typical 4–5 scene (`10–15s`) ad:** **`~4–6 minutes`** and **`~$2.00–$2.60`** (or **`~$2.80–$3.60`** for a cost-optimized 12-scene montage using `kling-v3-pro` at `3s` + `ltx-fast` at `720p`).

---

## Real-World Fixes Discovered & Patched During This Run
- **Native aspect ratio on `fal-ai/flux-pro/kontext` edits:** Added `_fal_aspect_ratio()` in `src/media_mcp/images.py` so editing a `16:9` character sheet into `9:16` storyboard frames returns native `9:16` framing without side cropping.
- **Photo-to-character-sheet stylization:** Added `source_reference` to `generate_character_sheet()` so an imported real photo (`tania.webp`) can seed the locked 3-view character sheet directly.
- **Direct `fal.ai` LTX 2.3 endpoint slugs:** Updated `FAL_DIRECT_ENDPOINTS` in `src/media_mcp/video.py` from `fal-ai/ltx-2/...` to `fal-ai/ltx-2.3/...`.
- **Transient network retries:** Added 3× connect/read timeout retries with backoff in `storage.fetch_url()` (CDN downloads from `v3b.fal.media`) and `video._fal_get_json()` (`queue.fal.run` polling) so temporary network hiccups never drop paid generations.

---

## Outputs Inventory
| Folder / File | Description |
|---|---|
| `visualize/character_sheet_chr-ed05ff3b.png` | Locked 3-view cartoon character sheet stylized from `tania.webp` |
| `visualize/contact_sheet_1_cities_cs-e4e2cd48.png` | Contact Sheet 1 (`S1` Departure + `S2`–`S6` five SEA cities) |
| `visualize/contact_sheet_2_highlights_cs-a889575e.jpg` | Contact Sheet 2 (`S7`–`S11` POC, Demo, Workshop, Rooftop, Airport) |
| `visualize/s10a_fixed_cool_evening_ref-7831c25b.png` | Color-corrected cool blue-hour Rooftop Networking frame (`S10-A`) |
| `visualize/s11a_fixed_cool_twilight_ref-59845e15.png` | Color-corrected cool modern evening Airport Return frame (`S11-A`) |
| `visualize/scene12_map_end_card_preview.png` | Deterministic `$0` 6-city SEA route map end card preview |
| `animatic/va_week_sea_beat_synced_animatic.mp4` | Beat-synced 12-bar draft animatic (`720×1280`, `24 fps`, `23.40s`) |
| `final/va_week_sea_final_9x16_24fps.mp4` | **Final rendered `1080×1920 @ 24.0 fps` CFR montage (`23.40s`, `21.8 MB`)** |
| `final/final_report.json` | Full clip list, cut starts, auto-trimmed lead-ins, and `qa_check` report |
