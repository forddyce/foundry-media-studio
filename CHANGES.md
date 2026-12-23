# Fork Changes & Local Hybrid Guide

This file tracks all modifications made on top of the upstream **Foundry Media Studio** repository (`jon-soong-msft/foundry-media-studio`), along with progress against [`improvement_plan.md`](improvement_plan.md).

---

## Quick Start (Hybrid Local Mode — $0 Hosting, On-Demand Only)

No background daemons, systemd services, or boot-time autostart are installed. The server only runs when you start it.

1. **Create your local config** (`.env` is git-ignored):
   ```bash
   cp .env.example .env
   # Add any API keys you want (e.g. FAL_KEY, GEMINI_API_KEY, OPENAI_API_KEY).
   # Leave keys blank to run completely free with mock images/video + free Edge-TTS.
   ```
2. **Start on-demand in HTTP mode** (foreground only — press `Ctrl+C` to stop):
   ```bash
   ./run_local.sh            # auto-detects providers from .env
   ./run_local.sh --mock     # forces guaranteed $0 mock mode
   ```
   - MCP endpoint: `http://127.0.0.1:8765/mcp`
   - Health check: `http://127.0.0.1:8765/health`
   - Signed local media route: `http://127.0.0.1:8765/api/media/...`
3. **Or connect an MCP client in on-demand `stdio` mode** (spawns per session and exits when done):
   ```json
   {
     "command": "/mnt/data/web/foundry-media-studio/run_local.sh",
     "args": ["--stdio"]
   }
   ```
4. **Run tests locally ($0):**
   ```bash
   cd src && ../.venv/bin/python -m pytest ../tests -v
   ```

---

## Changelog vs. Upstream

### 2026-12-23 — Live End-to-End Validation Demo (`demos/va-week-sea/`) & Direct `fal.ai` Hardening

Validated the full upgraded hybrid local pipeline end-to-end on a real `9:16` 12-bar Southeast Asia VA tour montage (`va-week-sea-montage-3dd47c`) using `tania.webp` as visual reference and direct `fal.ai` (`flux-pro/kontext` + `kling-v3-pro` + `ltx-2.3/image-to-video/fast`):

- **Tracked demo & full walkthrough:** [`demos/va-week-sea/README.md`](demos/va-week-sea/README.md)
  - Locked cartoon turnaround sheet (`chr-ed05ff3b`), 2 storyboard contact sheets (`S1`–`S11`), targeted cool-evening color-grading refinements for `S10-A` & `S11-A`, beat-synced 12-bar animatic (`23.40s`), 11 real `1080×1920` animated I2V clips (balanced shot-type routing: 5× `kling-v3-pro` + 6× `ltx-fast`), deterministic `$0` 6-city Map End Card, and final `1080×1920 @ 24.0 fps` CFR render (`demos/va-week-sea/final/va_week_sea_final_9x16_24fps.mp4`).
  - `auto_trim_lead_in` automatically trimmed frozen I2V ramp-up frames (`S3`: `0.8s`, `S4`: `0.7s`, `S5`: `0.1s`), and automated `qa_check` passed with **0 issues** (`static_lead_in_s: 0.0`, `max_freeze_s: 0.4`, `black_frame_ratio: 0.0`).
- **Measured Cost & Time Benchmark (12-scene `23.4s` vertical montage on `fal.ai`):**
  - **Actual total spend observed:** **`$5.44`** (`$10.00` starting balance → `$4.56` remaining). Only `~$0.04` (1 image) was lost to a CDN retry; the 404 on the old `ltx-2` slug and earlier 403 balance check billed `$0.00`.
  - **Exact API breakdown:**
    - `fal-ai/flux-pro/kontext` images: **1** character sheet + **22** storyboard drafts (11 scenes × 2 variants) + **1** CDN-retry draft + **2** targeted `S10-A`/`S11-A` color fixes = **26 images** (`~$1.00–$1.04`)
    - `fal-ai/kling-video/v3/pro/image-to-video` (`generate_audio=False`): **5 clips × 4s = 20s** (`~$3.00–$3.36`)
    - `fal-ai/ltx-2.3/image-to-video/fast` (`1080p`, `generate_audio=False`): **6 clips × 6s = 36s** (`~$1.08–$1.44`)
    - Local FFmpeg animatic, `1080×1920` final compose, Scene 12 Map End Card, `qa_check`, & Edge-TTS: **`$0.00`**
  - **Measured compute time (clean single run, excluding human review pauses):**
    - Character sheet: `~20s` · 22 storyboard drafts: `~3–4 min` · 2 color tweaks + beat-synced animatic: `~1 min` · 11-clip concurrent I2V batch: `~3.5–4.5 min` · Final `1080×1920` compose + QA: `~30s` → **`~8–10 min` total compute** (~12–15 min with review gates).
  - **Typical cost/time per single video (clean runs):**
    | Video Profile | Compute Time | Estimated `fal.ai` Cost |
    |---|---|---|
    | **12-scene `20–24s` montage (Balanced: 5× Kling 4s + 6× LTX Fast 6s + 1 Map card)** | `~8–10 min` | **`~$5.20–$5.40`** |
    | **12-scene `20–24s` montage (Cost-optimized: Kling 3s + LTX Fast 720p + `variants=2`)** | `~6–8 min` | **`~$2.80–$3.60`** |
    | **4–5 scene `10–15s` standard ad (2× Kling 4s + 2× LTX Fast 6s + 1 Motion Card + Edge-TTS)** | `~4–6 min` | **`~$2.00–$2.60`** |
    | **Image-only / Ken Burns + Motion Cards + Edge-TTS (no AI video)** | `~1–2 min` | **`~$0.30–$0.50`** (`$0` w/ Gemini free tier) |
  - **Tips to lower per-video cost:** Use `duration=3` on `kling-v3-pro` for fast 2s cuts; set `generate_audio=False` on music-driven montages; keep `variants=2`; use `$0` deterministic `motion_card`s for text/maps/CTAs; optionally route storyboard drafts to free-tier `GEMINI_API_KEY` (`IMAGE_PROVIDER=gemini`).
- **Live-run fixes applied to the codebase:**
  - `src/media_mcp/images.py`: Added `_fal_aspect_ratio()` to `_fal_edit()` so `flux-pro/kontext` outputs native `9:16` / `16:9` / `1:1` framing when editing from differently shaped references.
  - `src/media_mcp/service.py`, `scripts/local_server.py`, `src/function_app.py`: Added optional `source_reference` on `generate_character_sheet()` to stylize an imported real photo directly into a 3-view character sheet.
  - `src/media_mcp/video.py`: Updated direct `fal.ai` LTX endpoints in `FAL_DIRECT_ENDPOINTS` to `fal-ai/ltx-2.3/...` and added 3× network-timeout retries (`_fal_get_json`) for `queue.fal.run` status/result polling.
  - `src/media_mcp/storage.py`: Added 3× connect/read timeout retries with backoff in `fetch_url()` to survive transient CDN hiccups (`v3b.fal.media`).

---

### 2026-12-23 — Local & URL Asset Import (`import_asset`)

- Added `import_asset(project_id, source, kind, label)` in `src/media_mcp/service.py`, registered on both `scripts/local_server.py` and `src/function_app.py`.
- Imports local images (PNG/JPEG/WebP — auto-normalized to PNG), videos (MP4/MOV/WebM — auto-probed with poster & extracted audio stem), and audio files (MP3/WAV/M4A/AAC/OGG) into the project when `STORAGE_BACKEND=local`, or via `https://` URLs in any mode.
- Added unit tests in `tests/test_hybrid_local.py`.

---

### 2026-12-23 — Section 3: High-Leverage Engineering Upgrades

**Goal:** Remove sequential video-polling friction, add an automated pre-delivery QA gate, and lower Azure idle cost while speeding up FFmpeg renders.

#### Added Files
| File | Purpose |
|---|---|
| `tests/test_engineering_upgrades.py` | Tests for `start_video_batch` (bounded concurrency + 429 exponential backoff), `qa_check` / `analyze_clip_qa` (clean clip pass vs. black-frame/freeze/silence detection + optional vision QC), `infra/main.bicep` `devMode` + 4096 MB RAM, and MCP tool registration. |

#### Modified Files
| File | Changes from Upstream |
|---|---|
| `src/media_mcp/media_ops.py` | Added `analyze_clip_qa()` (checks duration/FPS, frozen I2V lead-in, mid-clip static freezes, near-black frames, and silent audio via `volumedetect`). |
| `src/media_mcp/service.py` | Added `start_video_batch()` (1–12 jobs with bounded concurrency `1–4`, exponential backoff on 429/5xx, optional `use_queue=True` Azure Storage Queue dispatch, and batch tracking in manifest) and `qa_check()` (automated FFmpeg QA gate + optional vision-model QC pass when `OPENAI_API_KEY` or `GEMINI_API_KEY` is configured). |
| `src/function_app.py`, `scripts/local_server.py` | Registered `start_video_batch` and `qa_check` MCP tools on both servers, and added the `@app.queue_trigger("video-jobs")` background worker in `src/function_app.py`. |
| `infra/main.bicep`, `infra/main.parameters.json` | Added `devMode` parameter (`DEV_MODE=false` default; set `true` for personal forks to skip VNet & Private Endpoints and cut idle cost from ~$19.84/mo to ~$0–$2/mo) and bumped default `instanceMemoryMB` from `2048` to `4096` for faster FFmpeg renders. |

---

### 2026-12-23 — Section 2: Visual Theme & Framing Diversity

**Goal:** Eliminate repetitive visual sameness by separating visual medium from per-scene lighting, providing curated art-direction presets, enforcing shot/angle variety, supporting locked visual character turnaround sheets, and routing shots across models + deterministic motion graphics.

#### Added Files
| File | Purpose |
|---|---|
| `src/media_mcp/themes.py` | 6 curated theme presets (`photoreal_handheld_doc`, `editorial_mixed_media`, `clean_2d_motion`, `architectural_tilt_shift`, `cinematic_anamorphic`, `stylized_isometric_3d`) with distinct `medium_style` + 5-beat `lighting_progression`; `shot_size`/`camera_angle`/`shot_type` normalizers; `validate_framing_diversity()`; `SHOT_TYPE_ROUTING` / `recommend_model_for_shot()`. |
| `tests/test_themes_and_framing.py` | Unit & FFmpeg render tests for theme presets, framing/lighting diversity warnings, shot-type routing, character sheet workflows, deterministic `motion_card` rendering/composition, and `media://themes` resource registration. |

#### Modified Files
| File | Changes from Upstream |
|---|---|
| `src/media_mcp/textcards.py` | Added `render_motion_card()` for deterministic full-frame `title_card`, `callout`, and `map` (route/city-stop) graphics ($0 video model cost, crisp Open Sans typography). |
| `src/media_mcp/service.py` | Added `generate_character_sheet()` (`chr-...` 3-view turnaround sheet); upgraded `visualize_storyboard()` to split `medium_style` from per-scene `scene_lighting`, support `theme` presets (auto-filling varied lighting progressions), validate `shot_size`/`camera_angle` variety, return per-scene `recommended_model`, and accept `character_reference`; updated `select_references()` to inherit/use `character_reference` during refinement; added `kind: "motion_card"` segment support in `compose_video()`; exposed themes, framing options, and shot-type routing in `catalog()`. |
| `src/function_app.py`, `scripts/local_server.py` | Exposed `media://themes` MCP resource, added `generate_character_sheet` MCP tool, and wired `theme`, `medium_style`, and `character_reference` on `visualize_storyboard` / `select_references`. |
| `src/media_mcp/guide.md`, `plugin/skills/foundry-ad-producer/SKILL.md`, `plugin/skills/foundry-media-visualize/SKILL.md`, `plugin/skills/foundry-media-video/SKILL.md` | Updated workflow instructions for Gate 1 theme selection, per-scene lighting/framing diversity, visual character sheets, and shot-type model routing + deterministic motion cards. |

---

### 2026-12-23 — Section 1: Motion & Editing Pipeline Upgrades

**Goal:** Eliminate choppy motion, flat pacing, and hard audio cuts across generated I2V clips.

#### Added Files
| File | Purpose |
|---|---|
| `tests/test_motion_pipeline.py` | Real FFmpeg tests covering static I2V lead-in detection, 120 BPM beat detection + beat-snapping, dynamic pacing, mixed-FPS strict CFR normalization, directional/whip `xfade` transitions, `setpts` speed ramps, J/L-cuts, transition whooshes, and camera-motion continuity validation. |

#### Modified Files
| File | Changes from Upstream |
|---|---|
| `src/media_mcp/media_ops.py` | Added `detect_static_lead_in()` (frame-diff detector for frozen I2V ramp-up frames that safely skips intentional tripod/still clips) and `detect_beats()` (lightweight FFmpeg PCM energy-flux + autocorrelation BPM/beat-grid detector with zero ML dependencies). |
| `src/media_mcp/compose.py` | Enforced strict CFR + shared timebase (`fps=fps=<fps>:round=near,settb=AVTB`) on every segment; added 18 `xfade` transitions + whip aliases (`whip_left`/`whip_right`/`whip_up`/`whip_down`); added `speed` (`setpts` + `atempo`) and monotonic `speed_ramp` (`ramp_in`/`ramp_out`/`ease`); added J-cuts (`audio_lead_in`, timeline `j_cut_seconds`) and L-cuts (`audio_tail_out`); added optional synthesized `transition_sfx` whooshes (`anoisesrc` + `bandpass`); added `dynamic_durations()` and `snap_segments_to_beats()`. |
| `src/media_mcp/service.py` | Added `CAMERA_MOTIONS` + `validate_camera_continuity()` warnings in `visualize_storyboard`; mapped `camera_motion` across LTX and Kling/MiniMax in `start_video`; stored `static_lead_in_s` in `get_video` asset metadata; defaulted `render_animatic` to `pacing="dynamic"`; updated `compose_video` to default to 24 fps, auto-trim static I2V lead-ins, wire J/L-cuts, transitions, speed ramps, transition whooshes, and first-class `timeline.music` with optional `align_cuts_to_beats` + ducking; updated `catalog()` timeline schema. |
| `src/function_app.py`, `scripts/local_server.py`, `scripts/local_call.py` | Exposed `pacing` on `render_animatic` and broadened `camera_motion` description on `start_video`; added `.env.local` loading (taking precedence over `.env`). |
| `src/media_mcp/guide.md`, `plugin/skills/foundry-ad-producer/SKILL.md`, `plugin/skills/foundry-media-audio/SKILL.md` | Updated agent instructions for 4–5s clips + auto lead-in trim, varied shot pacing, `camera_motion` continuity, directional `xfade` transitions, J/L-cuts, and beat-aligned music beds. |

---

### 2026-12-23 — Hybrid Local Mode & Pluggable Providers

**Goal:** Eliminate ~$16–$20/mo Azure idle costs and allow running/testing the full MCP server and FFmpeg editing pipeline locally on demand, with pluggable cloud AI providers and a `$0` mock mode.

#### Added Files
| File | Purpose |
|---|---|
| `scripts/local_server.py` | On-demand MCP server (`mcp 2.x` `MCPServer`) exposing all 12 tools, 2 prompts, 4 resources, `/health`, and the HMAC-signed `/api/media/{path}` route (with HTTP Range streaming). Supports `--transport http` (foreground, `127.0.0.1:8765`), `--transport stdio`, and `--mock`. |
| `run_local.sh` | Executable foreground launcher (`./run_local.sh`, `./run_local.sh --stdio`, `./run_local.sh --mock`). Never registers boot or background services. |
| `.env.example` | Documented template for local storage, provider overrides, and direct API keys (`FAL_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, or Azure Foundry). |
| `tests/test_hybrid_local.py` | Automated tests for local filesystem storage (CRUD, ETag concurrency, range reads, path traversal protection), provider auto-detection, full `$0` end-to-end mock pipeline, and local HTTP server `/health` + signed `/api/media/` routes. |
| `CHANGES.md` | This fork changelog and local hybrid usage guide. |

#### Modified Files
| File | Changes from Upstream |
|---|---|
| `src/media_mcp/config.py` | Added `storage_backend` (`local` / `azure`), `local_storage_dir`, per-capability provider routing (`IMAGE_PROVIDER`, `VIDEO_PROVIDER`, `SPEECH_PROVIDER`, global `MEDIA_PROVIDER`), direct API credentials/model overrides, `provider_summary()`, and `clear_settings_cache()`. Made Azure Foundry env vars optional unless a `foundry` provider is active. |
| `src/media_mcp/storage.py` | Added local filesystem storage backend under `LOCAL_STORAGE_DIR` (atomic writes, SHA-256 ETags, `.meta/` content-type metadata, path-escape guards, range reads, auto-generated `.media_link_secret`) alongside existing Azure Blob Storage support. Added `local_file_path()`, `is_local_url()`, and `to_data_uri()`. |
| `src/media_mcp/images.py` | Added pluggable image providers: direct `fal.ai` (`FLUX`), direct `OpenAI`, direct `Gemini/Imagen`, and `$0` offline `mock` generator (Pillow gradient + labeled prompt cards), while keeping Microsoft Foundry intact. |
| `src/media_mcp/video.py` | Added pluggable video providers: direct `fal.ai` queue API (`queue.fal.run` with env-overridable endpoints) and `$0` offline `mock` generator (FFmpeg MP4 + audio tone), while keeping Microsoft Foundry intact. |
| `src/media_mcp/speech.py` | Added pluggable speech providers: free `edge` (`edge-tts` neural voices, no API key), direct `OpenAI` TTS, and `$0` offline `mock` sentence-paced tone synthesizer, while keeping Azure Speech intact. |
| `src/media_mcp/service.py` | Added `_video_input_url()` so local reference frames are sent inline as data URIs when calling cloud `fal.ai` from `localhost` (no tunnel needed); routed text synthesis through `speech.synthesize_text()`; exposed active providers in `catalog()`. |
| `scripts/local_call.py` | Updated to load `.env` automatically (in addition to `src/local.settings.json` when present). |
| `.gitignore` | Added `.env`, `.env.local`, and `.local_data/` so local secrets and generated media stay out of git. |
| `README.md` | Added a brief top callout pointing to `CHANGES.md`. |

---

## Improvement Plan Tracker (`improvement_plan.md`)

- [x] **Hybrid local foundation** — local storage, pluggable providers, `$0` mock mode, on-demand HTTP & stdio server
- [x] **Section 1 — Motion & Editing Pipeline** — auto-trim I2V lead-in frames, dynamic shot pacing, strict CFR normalization + upgraded `xfade` transitions + `setpts` speed ramps, `camera_motion` continuity validator, J/L-cuts + transition whooshes + music bed with beat detection & ducking
- [x] **Section 2 — Visual Theme & Framing Diversity** — `medium_style` vs `scene_lighting` split, `media://themes` curated presets, `shot_size`/`camera_angle` diversity validator, `generate_character_sheet` visual references, shot-type model routing + deterministic `motion_card` segments (`title_card`/`callout`/`map`)
- [x] **Section 3 — Engineering Upgrades** — `start_video_batch` worker (bounded concurrency + 429 backoff + Azure Storage Queue trigger), server-side beat detection, `qa_check` automated frame-diff/black-frame/audio + optional vision QC gate, and `devMode` + `4096 MB` RAM in `infra/main.bicep`
