# Foundry Media Studio

> [!IMPORTANT]
> **Fork additions:** This fork adds an on-demand **hybrid local mode** (local storage, `$0` mock mode, pluggable `fal.ai` / `OpenAI` / `Gemini` / free `Edge-TTS` / Foundry providers, zero background/boot services) and pipeline upgrades. See **[`CHANGES.md`](CHANGES.md)** for the full list of changes and local quick start.

An MCP server and Agent Skills that give coding agents an image, video and narration studio on **Microsoft Foundry**.

GitHub Copilot (CLI, app and VS Code), Open Design and Copilot Cowork call a remote **Model Context Protocol (MCP)
server** on **Azure Functions**. It creates images, B-roll video with native sound effects, and narration, and every
model is reached through your own Foundry resource. The workflow is *visualize first*. Cheap storyboard drafts, your
picks, voice auditions and an animatic all come before any paid video, and then the server composes the final cut.

- **Deploy:** one `azd up`.
- **Auth:** clients sign in with Microsoft Entra ID, and the server calls Foundry with a managed identity instead of
  keys.
- **Storage and cost:** media stays in private storage, and the app scales to zero when idle.

> [!NOTE]
> This is a community project. It is not an official Microsoft product and is not supported by Microsoft.

![Foundry Media Studio high-level architecture](docs/architecture.png)

[![The twelve final frames of One Week, Six Cities](ads/one-week-six-cities/final-frames.jpg)](ads/one-week-six-cities/production-record.md)

*[One Week, Six Cities](ads/one-week-six-cities/production-record.md): a 23.4-second 9:16 montage made with this
server.*

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Models](#models)
- [Deploy with azd up](#deploy-with-azd-up)
- [Bill of materials](#bill-of-materials)
- [Connect a coding agent](#connect-a-coding-agent)
- [Usage guide](#usage-guide)
- [Troubleshooting](#troubleshooting)
- [Develop and test](#develop-and-test)
- [Repository layout](#repository-layout)
- [Responsible AI](#responsible-ai)
- [Security](#security)
- [License and notices](#license-and-notices)

## Features

- **The whole pipeline as MCP tools.** 12 tools cover projects, storyboards, picks, animatics, images, video jobs,
  narration and the final edit. The server also offers 2 prompts and 4 resources.
- **Visualize first.** Labeled contact sheets (S1-A, S1-B…), voice auditions and an animatic come before any paid
  video. The agent stops at each pick and waits for your answer.
- **B-roll with sound effects.** Kling v3 Pro and LTX 2.5 generate synchronized audio, and the server saves each
  clip's audio as a separate stem for the mix.
- **Narration** with Azure Speech: MAI-Voice, DragonHD and neural voices, fitted to a target length.
- **Final edit on the server** with ffmpeg. It handles clips and stills, crossfades, exact text overlays, burned-in
  captions plus an SRT, a ducked sound-effects bed, and loudness normalization (−14 LUFS by default).
- **Five Agent Skills**, so the agent follows the workflow without a long prompt:
  - `foundry-ad-producer`
  - `foundry-media-visualize`
  - `foundry-media-image`
  - `foundry-media-video`
  - `foundry-media-audio`
- **Keyless and private.** Clients use Entra ID, and Foundry and Storage use a managed identity. Storage sits behind
  private endpoints, and download links are signed and expire.
- **Cost guardrails.** A daily cap on generated video seconds, a maximum instance count, and 30-day media retention.
  Idle cost is about $20 a month (see [Bill of materials](#bill-of-materials)).

## Architecture

### How a request flows

1. **Connect.** The coding agent loads the Agent Skills, which describe the workflow. It then connects to the MCP
   endpoint (`/runtime/webhooks/mcp`, Streamable HTTP) with an Entra ID token for the `user_impersonation` scope.
2. **Authenticate.** App Service Authentication on the Function App validates the token, and requests without a
   token get a 401. The server publishes OAuth protected resource metadata, so clients find the tenant and the scope
   themselves.
3. **Generate.** Each tool calls a Foundry model deployment with the app's user-assigned managed identity. Key-based
   (local) authentication is off for Foundry, Storage and Application Insights.
4. **Store.** Results go to a private blob container. A per-project manifest records every asset, pick, video job and
   usage counter. A lifecycle rule deletes media after 30 days.
5. **Return.** Tools return asset IDs and signed download links that expire after 24 hours. Storage has no public
   endpoint, so the function serves the files at `/api/media/…`. On that route an HMAC signature takes the place of
   sign-in.

### What `azd up` deploys

| Resource | Configuration | Purpose |
|---|---|---|
| Function App | Flex Consumption (FC1), Linux, Python 3.13, 2,048 MB instances, up to 10 | MCP server, signed media route, ffmpeg edits |
| User-assigned managed identity | | Keyless access to Foundry, Storage and Application Insights |
| Microsoft Foundry resource and project | AIServices (S0), local auth disabled | Six model deployments, plus Azure Speech for narration |
| Storage account | StorageV2, Standard LRS; public network access and shared keys disabled | App package, MCP queues, and the media container with its 30-day lifecycle rule |
| Virtual network | App-integration subnet and private-endpoint subnet | Private path from the app to storage |
| Private endpoints and private DNS zones | Blob and queue | Private access to the storage account |
| Log Analytics and Application Insights | Workspace-based, local auth disabled, 30-day retention | Logs and traces |
| Entra app registration and service principal | Exposes `user_impersonation`; pre-authorizes VS Code, Azure CLI and the GitHub Copilot app and CLI | OAuth for MCP clients |
| Role assignments | See the list below | For the managed identity, and for you so you can test |

The role assignments are:

- **Foundry resource:** Cognitive Services User and Foundry User.
- **Storage account:** Storage Blob Data Owner and Storage Queue Data Contributor.
- **Application Insights:** Monitoring Metrics Publisher.

The diagram source is [`docs/architecture.svg`](docs/architecture.svg). To re-render the PNG, see
[Develop and test](#develop-and-test).

## Models

| Capability | Model (Foundry deployment) | Notes |
|---|---|---|
| Final images and reference frames | `gpt-image-2` | Any width×height in multiples of 16, up to 4K |
| Storyboard drafts | `gpt-image-2.5-flare` | Fast and cheap at low quality, for previsualization |
| Video and B-roll | `Fal-LTX-2.5-Fast`, `Fal-LTX-2.5-Pro`, `Fal-Kling-V3-Pro`, `Fal-MiniMax-H3-Max` | Preview; text-to-video and image-to-video. LTX and Kling generate synchronized audio |
| Narration | Azure Speech text to speech in the Foundry resource | `en-US-Harper:MAI-Voice-2.1` (default, preview), DragonHD and neural voices |
| Sound effects | Native audio of the Kling and LTX clips | Foundry has no standalone sound-effects or music model. Steer it with `sound_design` |

Sora 2 isn't used. It's retired: OpenAI shut down the API on 24 September 2026, and the Foundry deployment is
deprecated.

**fal data handling:** Foundry offers the fal models, but they run outside Microsoft facilities. Prompts and input
images are shared with fal under fal's terms. The `Microsoft.CognitiveServices/Fal.EnableDeploy` preview feature must
be registered on the subscription.

## Deploy with azd up

### Prerequisites

- An Azure subscription where you can create resource groups and role assignments. You need **Owner**, or
  **Contributor** plus **Role Based Access Control Administrator**.
- Permission to register applications in Microsoft Entra ID. Members have it by default; otherwise you need the
  Application Developer role. If your tenant requires a service management reference on app registrations, set
  `SERVICE_MANAGEMENT_REFERENCE` (see [Configuration](#configuration)).
- Quota in **East US 2** for the model deployments: gpt-image-2 (capacity 2), gpt-image-2.5-flare (4) and each of
  the four fal video models (2).
- Tools:
  - [Azure Developer CLI](https://aka.ms/azd) 1.40 or later.
  - [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli).
  - Python 3.13 and Git.
  - On Windows, PowerShell 7 (`pwsh`), which azd uses to run the hook.

  Tested with azd 1.40.1, Azure CLI 2.94.1 and Python 3.13.14.

### Deploy

1. Sign in.

   ```powershell
   azd auth login
   az login
   ```

2. Register the fal preview feature, once per subscription. The fal video models need it, and registering it
   accepts fal's terms for your organization.

   ```powershell
   az feature register --namespace Microsoft.CognitiveServices --name Fal.EnableDeploy
   az feature show --namespace Microsoft.CognitiveServices --name Fal.EnableDeploy --query properties.state -o tsv
   az provider register -n Microsoft.CognitiveServices
   ```

   Repeat `az feature show` until it prints `Registered`. To deploy without the video models, skip this step and
   run `azd env set DEPLOY_FAL_MODELS false` after step 3. The image and narration tools still work.

3. Get the template and create an environment.

   ```powershell
   azd init -t jon-soong-msft/foundry-media-studio -e media-studio -l eastus2
   ```

   Alternatively, `git clone` the repository and run `azd env new media-studio --location eastus2`.

4. Provision and deploy.

   ```powershell
   azd up
   ```

   azd asks for a subscription and then does three things:
   - Runs the `preprovision` hook. `scripts/ensure_secret.py` writes a random `MEDIA_LINK_SECRET` into
     `.azure/<env>/.env`, which git ignores.
   - Provisions `infra/main.bicep`.
   - Builds `src/` remotely and deploys it to the Function App.

### Check the deployment

```powershell
azd env get-value MCP_SERVER_URL
python -m venv .venv
.venv\Scripts\pip install -r src\requirements.txt
.venv\Scripts\python scripts\mcp_client.py --remote list
```

The last command signs in with your Azure CLI token and lists the 12 tools. The first call after the app has been
idle can take 10–20 s (cold start). On macOS and Linux, use `.venv/bin/pip` and `.venv/bin/python`.

### Configuration

Set a value with `azd env set NAME value`, then run `azd provision`.

| Variable | Default | Effect |
|---|---|---|
| `MAX_VIDEO_SECONDS_PER_DAY` | `300` | Daily cap on generated video seconds, across all callers |
| `DEPLOY_FAL_MODELS` | `true` | `false` skips the fal video models, leaving images and narration only |
| `PRE_AUTHORIZED_CLIENT_IDS` | VS Code, Azure CLI, GitHub Copilot app and CLI | Client apps that can call the MCP API without a consent prompt |
| `BIND_SCOPE_TO_SERVER_URL` | `true` | Also registers the server URL as an Application ID URI, which GitHub Copilot needs. Set `false` if your tenant blocks HTTPS identifier URIs on unverified domains |
| `SERVICE_MANAGEMENT_REFERENCE` | empty | Service management reference that some tenants require on app registrations |

Other settings are parameters in `infra/main.bicep`:

- `maximumInstanceCount` (10)
- `instanceMemoryMB` (2048; 4096 renders faster)
- `mediaRetentionDays` (30)
- `defaultVoice`
- the model capacities

### Update and redeploy

- Code changes: `azd deploy`.
- Infrastructure or configuration changes: `azd provision`, or `azd up` for both.

### Clean up

```powershell
$appId = azd env get-value ENTRA_APPLICATION_ID
azd down --purge
az ad app delete --id $appId
```

`azd down --purge` deletes the resource group and purges the soft-deleted Foundry resource. The Entra app
registration is a tenant-level object that `azd down` doesn't remove, so the last command deletes it.

## Bill of materials

This estimate uses East US 2 pay-as-you-go list prices in USD, from the Azure Retail Prices API on
16 December 2026. The reference month is 8 vertical montages like *One Week, Six Cities*, about two a week, with the
usage per production measured on that real production. For the assumptions, unit prices, cost drivers, changelog
and steps to rebuild it in the Azure Pricing Calculator, see [`docs/bom.md`](docs/bom.md).

| # | Service | Configuration | Monthly (USD) |
|---|---|---|---|
| 1 | Azure Functions | Flex Consumption, 2,048 MB, on demand; 20,000 GB-s, 2,000 executions | 0.52 |
| 2 | Storage account | Standard LRS, Hot; 10 GB with 30-day retention; queue and blob operations | 0.72 |
| 3 | Private Link | 2 private endpoints (blob, queue) × 730 h; 10 GB processed each way | 14.80 |
| 4 | Azure DNS | 2 private zones; 0.1M queries | 1.04 |
| 5 | Log Analytics + Application Insights | 1 GB ingestion, 30-day retention | 2.76 |
| 6 | Virtual network | 1 VNet, 2 subnets | 0.00 |
| 7 | Microsoft Foundry | Resource and project; no fixed fee | 0.00 |
| 8 | gpt-image-2.5-flare | 576 low-quality drafts | 6.34 |
| 9 | gpt-image-2 | 96 high-quality final frames | 16.18 |
| 10 | Kling v3 Pro (fal) | 288 s image-to-video with native audio | 53.22 |
| 11 | LTX 2.5 and MiniMax H3 (fal) | Deployed, pay per use; not used in the reference month | 0.00 |
| 12 | Azure Speech | Available; the reference montage has no voiceover | 0.00 |
| 13 | Microsoft Entra ID | App registration, service principal and managed identity | 0.00 |
| 14 | Bandwidth | 10 GB of downloads (first 100 GB a month free) | 0.00 |
| | **Total** | **$1,146.96 a year** | **95.58** |

| Production | Generation cost (USD) |
|---|---|
| One Week, Six Cities: 72 drafts, 12 final frames, 36 s of Kling with audio | 9.47 |
| Optional: a 6 s LTX 2.5 Fast motion test at 720p | 0.54 |
| Optional: a voiceover, with auditions, of about 600 characters at the Neural HD rate | 0.01 |

- **Idle cost** is the fixed part: $19.84 a month, mostly the two private endpoints. Unused free grants for
  Functions and Log Analytics bring it down to $16.56.
- **Video seconds** drive the rest. Kling v3 Pro with audio costs $0.1848 a second.
  - Test motion with LTX 2.5 Fast at 720p ($0.09 a second).
  - Keep the visualize-first gates.
  - The default `MAX_VIDEO_SECONDS_PER_DAY` of 300 caps Kling spend at about $55 a day.

## Connect a coding agent

**How sign-in works.**

- **Scope.** The Entra app registration exposes `user_impersonation` on both `api://…` and the MCP server URL.
- **Advertised scope.** The protected resource metadata (`/.well-known/oauth-protected-resource/runtime/webhooks/mcp`)
  advertises `https://<function-app>.azurewebsites.net/runtime/webhooks/mcp/user_impersonation`. This scope is bound
  to the server origin, which is what GitHub Copilot validates.
- **Pre-authorized clients** (no consent prompt):
  - VS Code (`aebc6443-…`)
  - Azure CLI (`04b07795-…`)
  - The GitHub Copilot app and CLI native Entra clients `5ecc71bb-0fa6-4d6b-a31b-de12184c4b1a` and
    `ea31b3ac-3225-4c75-b81e-34e3091871d5`

To change the list, run `azd env set PRE_AUTHORIZED_CLIENT_IDS …`. If your environment already sets that variable,
add the two Copilot IDs to it and run `azd provision`.

### GitHub Copilot CLI and the GitHub Copilot app

The CLI and the app share `~/.copilot` (MCP config, skills and MCP sign-ins), so you set them up once for both.

1. **Prerequisites.**
   - The server is deployed (`azd up`).
   - Your work account can sign in to the server's Entra tenant, as a member or a guest.
   - You have a current Copilot CLI (`copilot --version`; tested with 1.0.126).

   Get the URL with `azd env get-value MCP_SERVER_URL`.
2. **Add the MCP server.** Run `copilot mcp add --transport http foundry-media-studio <url>`, or add this entry
   under `mcpServers` in `~/.copilot/mcp-config.json`:

   ```json
   "foundry-media-studio": {
     "type": "http",
     "url": "https://<function-app>.azurewebsites.net/runtime/webhooks/mcp",
     "tools": ["*"]
   }
   ```

   Don't add `oauthClientId`. VS Code also reads this file, and a pinned client ID switches VS Code from its
   built-in Microsoft sign-in to a generic OAuth flow that fails (see [Troubleshooting](#troubleshooting)).
3. **Install the skills.** Run `Copy-Item plugin\skills\* $HOME\.copilot\skills -Recurse -Force`, then start a new
   session. `/skills` should list `foundry-ad-producer`, `foundry-media-visualize`, `foundry-media-image`,
   `foundry-media-video` and `foundry-media-audio`.
4. **Sign in once, from the CLI.**
   1. Start an interactive `copilot` session and run `/mcp auth foundry-media-studio`.
   2. A Windows sign-in window opens. Pick the work account that can access the server's tenant.
   3. Run `/mcp get foundry-media-studio`. It should show the server connected with 12 tools.

   Automatic sign-in at startup can fail for guest accounts (see [Troubleshooting](#troubleshooting)); the explicit
   `/mcp auth` works. Non-interactive runs (`copilot -p …`) can't open the sign-in window, but they reuse this
   sign-in.
5. **GitHub Copilot app.** Open a new session; the server connects with the sign-in from step 4. If the app shows
   the server as needing sign-in, for example after the sign-in expires, use the app's sign-in prompt or repeat
   step 4 in the CLI.
6. **Create content.** See the [Usage guide](#usage-guide).

### VS Code

VS Code's Copilot harness reads the same `~/.copilot/mcp-config.json`, so the entry from step 2 also works in
VS Code. To share the server with your team, put the entry in a workspace-root `.mcp.json` instead. This repository's
`.gitignore` keeps that file out of git because it holds your server URL.

1. Run **Chat: Open Customizations** and select **MCP Servers**.
2. Start `foundry-media-studio` and allow the Microsoft sign-in when prompted. VS Code's built-in Microsoft provider
   handles Entra authorization servers, and its client is pre-authorized.
3. To use the skills in a workspace, copy `plugin/skills/*` to `.github/skills/`.

### Non-interactive runs: local bridge with Azure CLI sign-in

Copilot can't renew its broker sign-in in a non-interactive run: `copilot -p`, a piped prompt, or Open Design. Once
the access token expires, after about an hour, those runs fail with "sign-in required".

`scripts/mcp_bridge.py` is a local stdio MCP server that relays tools, resources and prompts to the remote server.
It authenticates with an Azure CLI token (Azure CLI is pre-authorized) and renews it silently. Run `az login` to the
server's tenant, then use this entry in `~/.copilot/mcp-config.json` instead of the HTTP one:

```json
"foundry-media-studio": {
  "type": "local",
  "command": "<repo>\\.venv\\Scripts\\python.exe",
  "args": ["<repo>\\scripts\\mcp_bridge.py", "--url", "<MCP server URL>",
           "--scope", "<MCP server URL>/user_impersonation", "--tenant", "<tenant id>"],
  "tools": ["*"]
}
```

The same entry works in interactive sessions, without a sign-in prompt. After a dropped connection, the bridge
retries the read-only tools (`get_guide`, `get_project`, `get_video`, `list_voices`). It never retries tools that may
start paid work, so a lost response can't submit a video job twice.

### Open Design

[Open Design](https://github.com/nexu-io/open-design) works with this server through its
[external media orchestration](https://github.com/nexu-io/open-design/blob/main/docs/external-media-orchestration.md)
pattern. Open Design provides the design context, previews and artifacts. This server owns the model access,
budgets and routing.

1. **Choose the agent.** In Open Design, choose **GitHub Copilot CLI**. Open Design starts your installed `copilot`
   non-interactively (`--allow-all-tools`, prompt on stdin), so it loads `~/.copilot/mcp-config.json` and
   `~/.copilot/skills`.
2. **Configure the server.** Use the bridge entry above for `foundry-media-studio`. Adding the server in Open Design's
   own MCP settings doesn't reach Copilot runs, because Open Design passes its MCP servers only to Claude-style and
   ACP agents.
3. **Leave Open Design's media providers empty.** Don't configure providers such as Fal.ai.
   - Its Fal.ai provider can't call Foundry's fal deployments. The auth header, URL path and request body all
     differ, and it downloads results without a token.
   - The desktop app always runs with Open Design media enabled. Runs started through Open Design's HTTP API can pass
     `"mediaExecution": {"mode": "disabled"}` to turn it off.
4. **Add a Global rule.** Add the text below to **Settings → Global rules** so that every chat uses these skills
   without you naming them. Open Design adds Global rules to each run's prompt as user instructions. Without the
   rule, Open Design sends a generic video request to its own media models (which ask for a provider API key) or to
   motion-design/HyperFrames.

   ```text
   Media generation (my standing requirement for every project):
   - Make every AI-generated image, video clip, narration and sound effect with the foundry-media-studio MCP tools only. They run my Microsoft Foundry models. Do not use `od media generate`, Open Design media models or providers, or any other provider, and do not ask me for a provider API key. If the foundry-media-studio tools are unavailable in this run, tell me and stop instead of switching providers.
   - For any video request (ad, promo, explainer, cinematic or multi-shot clip, B-roll), this is my required production method: follow my Copilot skill foundry-ad-producer and call get_guide first. For single assets use the foundry-media-image, foundry-media-video or foundry-media-audio skill. Use motion-design or HyperFrames only when I ask for motion graphics or HyperFrames by name.
   - Visualize first: storyboard drafts, voice auditions and an animatic come before any start_video call. At each pick (frames, voice, animatic) end the turn with a question-form of the options, and continue only after I answer.
   - Save the contact sheet, animatic and final MP4 and SRT into this project folder so I can open them here, because the links expire.
   ```

   If you edit the rule, keep these words out of it:
   - *verification*
   - *checklist*
   - *critique*
   - *judge*
   - *fix* or *revise* next to *review* or *inspect*

   Open Design 0.27 rejects instructions that contain them when it builds the prompt, so every chat would fail to
   start. The same rule also works as a project's own instructions, which win when the two conflict.
5. **Ask for content.** In an Open Design project, ask in plain words, for example "Make a 10-second video of …". At
   each pick (frames, voice, animatic), the agent ends its turn with a form and continues when you answer.

### Copilot Cowork

Microsoft 365 needs a statically registered OAuth client.

1. Run `python scripts/setup_cowork_client.py --create-secret`. It creates the client, grants the MCP scope, and
   prints the values and a one-time secret. Then run `azd provision` to pre-authorize the client.
2. In Teams Developer Portal, go to **Tools → OAuth client registration**. Enter the printed client ID and secret,
   the authorization and token URLs, and the scopes. Then copy the registration ID.
3. Run `python scripts/package_plugin.py`. It writes `dist/foundry-media-studio-plugin.zip`, with your server URL
   (from `azd env get-value MCP_SERVER_URL`) in the plugin's `.mcp.json`.
4. Upload the zip in Cowork under **Plugins → Add → Upload**. Cowork converts Claude-compatible packages, including
   the skills and the MCP connector. Reference the OAuth registration for the connector. Your Microsoft 365 admin may
   need to approve the plugin.

## Usage guide

### Quick start

1. Connect your agent and install the skills (see [Connect a coding agent](#connect-a-coding-agent)).
2. In a project folder, ask in plain words. For example, in Copilot CLI or the Copilot app:

   > Use the foundry-ad-producer skill to make a 15-second 16:9 promo for [your product], ending on [your call to
   > action] and [your URL]. Visualize first and let me pick the frames and the voice before generating video. Save
   > the final MP4 and SRT to ./ads/promo.

3. Answer at each pick:
   - For the frames, reply with labels such as `S1-B, S2-A, S3-C`.
   - Choose a voice from the auditions.
   - Approve or adjust the animatic.

   Video generation starts only after that.
4. The agent saves the final MP4 and SRT into your folder. Download links expire after 24 hours, and `get_project`
   returns fresh ones.

For single assets, name a skill:

| Skill | Example request |
|---|---|
| `foundry-media-visualize` | "Storyboard a six-scene 9:16 montage of a product launch day, three drafts per scene, warm cinematic light." |
| `foundry-media-image` | "Make two 1536x864 hero images of an isometric AI workbench with a blue glow and no text." |
| `foundry-media-video` | "Animate my picked frame into a 4-second Kling clip with a soft whoosh and digital chimes, no music." |
| `foundry-media-audio` | "Audition three voices for this 20-word script and fit the best one to 8 seconds." |

### The visualize-first workflow

| # | Stage | Tools | Runs on | Typical cost | You decide |
|---|---|---|---|---|---|
| 1 | Plan | `get_guide`, `create_project` | | Free | The brief |
| 2 | Storyboard drafts | `visualize_storyboard` | gpt-image-2.5-flare, low quality | About $0.011 a draft | One label per scene |
| 3 | Final frames | `select_references` | gpt-image-2, high quality | About $0.17 a frame | |
| 4 | Voice | `list_voices`, `synthesize_speech` | Azure Speech | $22 per million characters (HD voices) | The voice |
| 5 | Animatic | `render_animatic` | ffmpeg on the server | Hosting only | The pacing |
| 6 | Video and B-roll | `start_video`, `get_video` | Kling v3 Pro, LTX 2.5, MiniMax H3 | $0.05–0.30 a second | |
| 7 | Final edit | `compose_video` | ffmpeg on the server | Hosting only | Sign-off |
| 8 | Collect | `get_project` | | Free | What to keep |

### Worked example: One Week, Six Cities

A 23.4-second vertical montage of a solutions engineer's week across Southeast Asia, made in Open Design with
GitHub Copilot CLI and this server. It has twelve scenes, each one bar of music long (1.95 s at about 123 BPM), with
one stylized hero throughout. Production record and files:
[`ads/one-week-six-cities/`](ads/one-week-six-cities/production-record.md).

**How the work was split**

| Layer | Component | Role in this production |
|---|---|---|
| 1. You | Open Design | Brief, decisions at four pick gates, preview of saved files |
| 2. Agent | GitHub Copilot CLI with the `foundry-ad-producer` skill and the Open Design Global rule | Shot prompts, hero consistency, pick-gate forms, tool calls, the local edit |
| 3a. Service | Foundry Media Studio MCP server | The only route to the models: project manifest, contact sheets, final frames, video jobs |
| 3b. Local tools | ffmpeg on the creator's PC | Beat grid, animatics, bar-locked cut, mix, end line |
| 4. Models | Microsoft Foundry | gpt-image-2.5-flare, gpt-image-2, Kling v3 Pro |
| 5. Output | Project folder | Storyboards, final frames, animatics, clips, final MP4 and SRT |

**Steps and pick gates**

1. **Brief.** For example:

   > Make a 20-second vertical 9:16 montage of a solutions engineer's week across six Southeast Asian cities:
   > departure, five city hops, a POC, an executive demo, a workshop, rooftop networking, the airport and a map end
   > card. One stylized hero with the same olive backpack and blue lanyard in every shot; warm golden-hour,
   > game-render look. Time the cuts to my licensed music track, one bar per scene. Visualize first.

2. **Gate 1, sound.** No voiceover, the music track as the only music, and clip sound effects low underneath.
3. **Drafts.** `visualize_storyboard` with `aspect_ratio: "9:16"` and three variants per scene. Each call covers up
   to six scenes, so 12 scenes took two contact sheets. A second round redrew them in the final look: 72 drafts in
   total.
4. **Gate 2, frame picks.** One label per scene, for example `S1-B, S2-A, S3-C, …`.
5. **Final frames.** `select_references` with `final_size: "1080x1920"` re-rendered each pick with gpt-image-2. While
   some picks are still pending, call it again with the same picks.
6. **Animatic.** The agent measured the tempo and cut stills on the beat locally with ffmpeg. `render_animatic` is
   the server-side option when you don't need a beat grid.
7. **Gates 3 and 4, pacing and approval.** After one animatic the request was "No captions, equal scene lengths,
   longer city shots". After the next it was "Approved, animate all 12".
8. **Clips.** Twelve `start_video` jobs with `model: "kling-v3-pro"`, `mode: "image"`, the picked `ref-…` frame,
   `duration: 3`, `aspect_ratio: "9:16"` and native audio. Each was collected with `get_video`. The jobs were sent
   one at a time after a rate-limit response.
9. **Edit.** Each clip was trimmed to one bar, using the start of the clip or, for the four scenes whose key moment
   comes last, the end. The end line fades in over the map. `compose_video` is the server-side alternative for this
   step.

**Result.** 72 drafts, 12 final frames and 36 s of video cost $9.47 at list prices. The repository version keeps the
picture and uses only the clips' sound effects. The original cut was timed to a music track that isn't
redistributed here.

[![Second-round storyboard for scenes 1–6](ads/one-week-six-cities/storyboard-contact-sheet.jpg)](ads/one-week-six-cities/storyboard-contact-sheet.jpg)

Files:

- [`one-week-six-cities_9x16_sfx-only.mp4`](ads/one-week-six-cities/one-week-six-cities_9x16_sfx-only.mp4)
- [Production record](ads/one-week-six-cities/production-record.md)

### MCP tools, prompts and resources

| Tool | Purpose |
|---|---|
| `get_guide` | Read first: the workflow, model catalog, limits and the `compose_video` timeline schema |
| `create_project`, `get_project` | The project manifest: every asset, pick, job and usage counter, plus fresh links |
| `visualize_storyboard` | Draft variants per scene, returned as one labeled contact sheet (S1-A, S1-B…) |
| `select_references` | Lock the user's picks as exact-size reference frames (gpt-image-2 refinement) |
| `render_animatic` | Cheap preview: picked frames with Ken Burns motion, temporary narration and captions |
| `generate_image` | Generate or edit images, optionally with reference assets and a mask |
| `start_video`, `get_video` | Asynchronous video and B-roll jobs. Each result is stored as an MP4, a native-audio sound-effects stem and a poster |
| `synthesize_speech`, `list_voices` | Narration and voice auditions, fitted to a target duration |
| `compose_video` | Final edit: clips and stills, crossfades, exact text overlays, captions, a ducked sound-effects bed, loudness |

- **Prompts:** `plan_ad_video`, `broll_shotlist`.
- **Resources:**
  - `media://guide`
  - `media://catalog` (models, limits, timeline schema)
  - `media://projects/{project_id}`
  - `media://diagnostics`

### Tips

- **Describe the picture, not the words.** Models don't draw text reliably, so add titles, labels and URLs as
  `compose_video` overlays.
- **Keep a character consistent.** Describe the same outfit and props in every scene prompt and pass one shared
  `style`.
- **Vertical video:** use `aspect_ratio: "9:16"` for drafts, `final_size: "1080x1920"` for reference frames, and
  `aspect_ratio: "9:16"` for clips.
- **Test motion cheaply** with `ltx-fast` at 720p. Render finals with `kling-v3-pro` (cinematic, native sound
  effects) or `ltx-pro`.
- **Steer the sound effects** with `sound_design`, for example "soft whoosh, digital chimes, low synth hum, no
  dialogue, no music".
- **Fit narration** with `target_seconds`, which speeds the read up by at most 35%. About 20–24 words fit in 10
  seconds of narration.
- **Video jobs are asynchronous.** `start_video` returns a `job_id`, and `get_video` waits up to 150 s per call. If a
  provider rate-limits, send jobs one at a time.
- **Keep what you need.** Download it: links expire after 24 hours, and media is deleted after 30 days.

### Rights and responsible use

- **Rights to inputs.** Use only reference images, footage, logos and music that you have the rights to use. The
  server never adds music, and Foundry has no music model.
- **People and brands.** Don't prompt for real people, celebrities or brand logos. The tool descriptions and skills
  tell agents to avoid them.
- **Disclosure.** Label AI-generated images, video and voices where platforms or laws require it.
- **Confidentiality.** The fal video models run outside Microsoft facilities, so don't send confidential material to
  them.
- **Commercial use.** Check the terms of each model first: the Microsoft Product Terms, and fal's and the model
  provider's terms for Kling, LTX and MiniMax.

## Troubleshooting

- **`ENTRA_CONFIG: the authenticator rejected the configuration [code 2002]`, or "Access denied for the resource".**
  Copilot's silent Entra sign-in failed. This is typical when your account is a guest in the server's tenant. Sign in
  explicitly: run `/mcp auth foundry-media-studio` in an interactive CLI session, or use the app's sign-in prompt,
  then pick your account. Also check that the deployment still pre-authorizes the client IDs listed above.
- **VS Code: `AADSTS50011: The redirect URI 'http://127.0.0.1:33418/' … does not match …`.**
  - **Cause:** the server entry VS Code used pins `oauthClientId`, usually inherited from
    `~/.copilot/mcp-config.json`. With a pinned client, VS Code runs its generic OAuth flow with the
    `127.0.0.1:33418` redirect, which the Microsoft-owned VS Code client doesn't allow.
  - **Fix:**
    1. Remove `oauthClientId` and `oauthPublicClient` from the entry.
    2. Run **Authentication: Remove Dynamic Authentication Providers** to drop the stale provider.
    3. Restart the server.
- **"Entra scope binding validation bypassed for an unbound scope"** in the logs means the advertised scope isn't
  on the server URL. Keep `BIND_SCOPE_TO_SERVER_URL=true`.
- **"MCP servers: 1 still pending"** on the first call after idle is the Flex Consumption cold start, which takes
  about 10–20 s.
- **`MCP server 'foundry-media-studio': sign-in required` in `copilot -p` or Open Design runs.** A non-interactive
  run can't renew the broker sign-in. Use the bridge entry (see
  [Non-interactive runs](#non-interactive-runs-local-bridge-with-azure-cli-sign-in)). Or run
  `/mcp auth foundry-media-studio` in an interactive session first, which lasts until the token expires.
- **Logs** are in `~/.copilot/logs/process-*.log`; search for `oauth_entra`, `OneAuth` or `foundry-media-studio`.
  `python scripts\mcp_client.py --remote list` checks the server independently with an Azure CLI token.
- **The GitHub.com Copilot cloud agent** can't complete interactive Entra sign-in for a remote MCP server. It would
  need a bridge that authenticates with a workload identity, which isn't included here.

## Develop and test

```powershell
python -m venv .venv; .venv\Scripts\pip install -r src\requirements.txt pytest
cd src; ..\.venv\Scripts\python -m pytest ..\tests -q; cd ..          # unit and ffmpeg render tests
.venv\Scripts\python scripts\mcp_client.py --remote list             # remote MCP with an Azure CLI token
.venv\Scripts\python scripts\mcp_client.py --remote call create_project '{"title":"test"}'
```

`scripts/mcp_client.py` reads `MCP_SERVER_URL` and `MCP_SCOPE` from `azd env get-values`. Storage is private, so the
service runs end to end only in Azure. Locally you can exercise the Foundry calls directly.

**Architecture diagram.** `docs/architecture.svg` is a plain SVG that you can edit in any vector editor. To re-render
the PNG, run this from the repository root with headless Edge (PowerShell). If you change the SVG's `width` or
`height`, set `--window-size` to match.

```powershell
& "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe" --headless=new --force-device-scale-factor=2 `
  "--window-size=1600,852" "--user-data-dir=$env:TEMP\edge-render" `
  "--screenshot=$PWD\docs\architecture.png" "$PWD\docs\architecture.svg" | Out-Null
```

Edge prints a few harmless log lines, and the last one reports the bytes written to `architecture.png`.

## Repository layout

```
infra/            Bicep: Foundry + model deployments, Flex Consumption app, VNet + private endpoints, storage, monitoring, Entra app
src/              Function app (function_app.py) and the media_mcp library (images, video, speech, compose, storage…)
plugin/           Agent Skills, plugin manifests (plugin.json, .claude-plugin) and .mcp.json (placeholder URL)
scripts/          MCP test client, stdio bridge (Azure CLI sign-in), plugin packager, Cowork client setup, local settings, secret hook
tests/            pytest: payloads, timeline/ffmpeg graph, captions, signed links, real renders
docs/             Architecture diagram (architecture.svg source, architecture.png) and the bill of materials (bom.md)
ads/              Example production: one-week-six-cities (9:16 montage with generated sound effects)
```

## Responsible AI

- **A person decides.** The agent stops at every pick (frames, voice, animatic) and spends on video only after
  approval.
- **No real people or logos.** Prompts, tool descriptions and skills steer agents away from real people,
  celebrities and brand logos. Exact text is added in the edit instead of being drawn by a model.
- **Content filtering.** The image models run with Foundry's default content filtering. Check the model cards for
  the partner video models.
- **Prebuilt voices only.** Narration uses prebuilt Azure Speech voices; this project doesn't clone voices. Tell
  listeners when a voice is synthetic, where that's appropriate.
- **You own the review.** Review generated media before you publish it, and follow the
  [Microsoft Responsible AI principles](https://www.microsoft.com/ai/responsible-ai).

## Security

- **Keyless.** The server calls Foundry, Storage and Application Insights with a managed identity, and key-based
  (local) authentication is off for all three.
- **Private storage.** It has no public network access and no shared keys. The app reaches it through private
  endpoints.
- **Authentication.** MCP clients authenticate with Entra ID, and unauthenticated requests get a 401. The media route
  accepts only HMAC-signed links that expire after 24 hours.
- **Secrets stay out of git.** The signing secret is generated into the azd environment by the `preprovision` hook.
  `.azure/`, `local.settings.json` and local MCP client configs are git-ignored.
- **Reporting a vulnerability.** Use **Security → Report a vulnerability** on this repository instead of a public
  issue.

## License and notices

**License.** The code and documentation are under the [MIT License](LICENSE).

**Sample media.** The images and video in `ads/` were generated with this server and are
provided as examples under the same license.

- They contain no real people, brand logos or third-party music, and cities appear as stylized illustrations of
  public skylines.
- The original cut of *One Week, Six Cities* was timed to a music track that isn't redistributed. The version here
  uses only the clips' generated sound effects.
- Model outputs are also subject to the terms of the models that made them.

**Third-party components**

| Component | License | Notes |
|---|---|---|
| [Azure-Samples/remote-mcp-functions-python](https://github.com/Azure-Samples/remote-mcp-functions-python) | MIT, Copyright (c) Microsoft Corporation | The Bicep in `infra/` (`main.bicep`, `main.parameters.json`, `abbreviations.json`, `bicepconfig.json` and the `app/` modules for the Function App, Entra app, RBAC, storage private endpoints and VNet) is adapted from this sample |
| [Azure Verified Modules](https://aka.ms/avm) | MIT | Referenced from the public Bicep registry (`br/public:avm/...`), not vendored |
| [Open Sans](https://github.com/googlefonts/opensans) | SIL Open Font License 1.1, Copyright 2020 The Open Sans Project Authors | Bundled in `src/media_mcp/fonts/` for overlays and contact sheets; see `OFL.txt` |
| Python packages in [`src/requirements.txt`](src/requirements.txt) | Each package's own license | Installed at build time, not vendored |
| [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) | BSD-2-Clause | Its wheels ship a static FFmpeg build under GPL v3. This repository doesn't include FFmpeg; if you redistribute a built package, follow FFmpeg's license |

**Trademarks.** This project may contain trademarks or logos for projects, products, or services. Use of Microsoft
trademarks or logos must follow
[Microsoft's Trademark & Brand Guidelines](https://www.microsoft.com/legal/intellectualproperty/trademarks/usage/general)
and must not cause confusion or imply Microsoft sponsorship. Any use of third-party trademarks or logos is subject to
those third parties' policies. GitHub Copilot, Open Design, fal, Kling, LTX and MiniMax are named only to describe
compatibility.

**Disclaimer.** The software is provided "as is", without warranty of any kind. You are responsible for the content
you generate with it and for complying with the terms of the services and models it calls.
