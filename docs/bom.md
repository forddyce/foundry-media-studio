# Bill of materials: Foundry Media Studio

| | |
|---|---|
| **Estimate date** | 2026-12-16 |
| **Region** | East US 2 (all resources). Image models use Global Standard deployments; Kling v3 Pro uses US Data Zone Standard |
| **Currency** | USD |
| **Term** | Pay-as-you-go retail list prices. No reservations, discounts or free grants applied |
| **Price source** | [Azure Retail Prices API](https://learn.microsoft.com/rest/api/cost-management/retail-prices/azure-retail-prices) (`prices.azure.com`), queried 2026-12-16. It's the price list the Azure Pricing Calculator uses |
| **Total monthly** | **$95.58**, which is **$1,146.96 a year** |
| **Fixed (idle) monthly** | $19.84 |
| **Variable (generation) monthly** | $75.74 |
| **Pricing Calculator share link** | *Not created yet.* Save and Share need a signed-in calculator session; see [§5](#5-reproducing-this-estimate) |

Your price depends on your agreement, currency and region. Check current prices before you commit to a budget.

## 1. Volumetric assumptions

**Reference month: 8 vertical montages, about two a week.**

| Production type | Per production (measured) | Count |
|---|---|---|
| Vertical montage, like [One Week, Six Cities](../ads/one-week-six-cities/production-record.md) (23.4 s, 9:16) | 72 storyboard drafts, 12 final frames at 1080×1920, 12 × 3 s Kling v3 Pro clips with native audio (36 s), no narration | 8 |

The reference montage doesn't use the LTX 2.5 or MiniMax H3 video models or Azure Speech. They're deployed and billed
per use, and §2 prices them as optional extras.

**Per-image token averages**, measured with Azure Monitor metrics on the Foundry resource during the six-cities
production on 2026-12-16. Image models bill per token, and tokens depend on size and quality.

| Image | Output tokens | Input tokens | Cost each |
|---|---|---|---|
| Draft: gpt-image-2.5-flare, low quality, 9:16 | 313 | 325 (text) | $0.0110 |
| Final: gpt-image-2, high quality, 1080×1920, from a picked draft | 5,300 | 1,192 (text and image, priced at the image-input rate) | $0.1685 |

**Hosting**

- Azure Functions Flex Consumption: 2,048 MB instances, on demand only (no always-ready instances), at most 10
  instances. About 2,500 GB-s and 250 executions per production, so 20,000 GB-s and 2,000 executions a month.
- Storage: Standard LRS, Hot tier. 10 GB on average, because media is deleted after 30 days. About 1,000,000 queue
  operations, 100,000 blob reads and 20,000 blob writes.
- Private networking: 2 private endpoints (blob, queue) running 730 h, with 10 GB processed in each direction. 2
  private DNS zones and 0.1 million queries.
- Monitoring: 1 GB a month of logs into a workspace-based Application Insights, with 30-day retention (included).
- Downloads: about 10 GB a month of media to your PC.
- Narration, when you add it: the default voice, MAI-Voice-2.1, bills on the *Neural HD Text to Speech* meter. Azure
  Cost Management showed this for this deployment on 2026-12-14.

**Free grants not applied.** They're shared per subscription or billing account, so other workloads may already use
them:

- Functions: 100,000 GB-s and 250,000 executions a month.
- Log Analytics: 5 GB a month.
- Internet egress: the first 100 GB a month.

In a subscription where they're unused, the total drops by $3.28 to $92.30.

**Out of scope:**

- Microsoft Defender for Cloud or other plans that a subscription policy enables.
- Support plans and taxes.
- GitHub Copilot and Open Design licenses.
- The PC that runs the agent.
- Microsoft Entra ID app registrations and managed identities, which have no charge.

## 2. Bill of materials

| # | Service | Configuration | Region | Monthly (USD) |
|---|---|---|---|---|
| 1 | Azure Functions | Flex Consumption (FC1), Python 3.13, 2,048 MB, on demand, max 10 instances; 20,000 GB-s, 2,000 executions | East US 2 | 0.52 |
| 2 | Storage account | StorageV2, Standard LRS, Hot; 10 GB; 1M queue ops, 100K reads, 20K writes; public network access disabled | East US 2 | 0.72 |
| 3 | Private Link | 2 private endpoints (blob, queue) × 730 h; 10 GB in + 10 GB out | East US 2 | 14.80 |
| 4 | Azure DNS | 2 private zones (`privatelink.blob`, `privatelink.queue`); 0.1M queries | Global | 1.04 |
| 5 | Log Analytics + Application Insights | Workspace-based, 1 GB ingestion, 30-day retention | East US 2 | 2.76 |
| 6 | Virtual network | 1 VNet, 2 subnets (app integration, private endpoints) | East US 2 | 0.00 |
| 7 | Microsoft Foundry | AIServices resource (S0) and project; no fixed fee | East US 2 | 0.00 |
| 8 | gpt-image-2.5-flare | Global Standard; 576 drafts: 180,288 output + 187,200 text input tokens | East US 2 (Global) | 6.34 |
| 9 | gpt-image-2 | Global Standard; 96 high-quality finals: 508,800 output + 114,432 input tokens | East US 2 (Global) | 16.18 |
| 10 | Kling v3 Pro (fal) | Data Zone Standard; 288 s image-to-video with native audio | East US 2 (US Data Zone) | 53.22 |
| 11 | LTX 2.5 Fast and Pro, MiniMax H3 Max (fal) | Global Standard; deployed and billed per second of video; not used in the reference month | East US 2 (Global) | 0.00 |
| 12 | Azure Speech text to speech | Neural HD meter (MAI-Voice-2.1, DragonHD voices); not used in the reference month | East US 2 | 0.00 |
| 13 | Microsoft Entra ID | App registration, service principal and user-assigned managed identity | Global | 0.00 |
| 14 | Bandwidth | 10 GB of internet egress (first 100 GB a month free) | East US 2 | 0.00 |
| | **Total** | | | **95.58** |

### Unit prices (East US 2, USD, retail)

| Retail Prices API meter | Price |
|---|---|
| Functions › Flex Consumption › On Demand Execution Time | $0.000026 per GB-s (first 100,000 GB-s a month free) |
| Functions › Flex Consumption › On Demand Total Executions | $0.40 per million (first 250,000 free) |
| Storage › General Block Blob v2 › Hot LRS Data Stored | $0.0184 per GB-month |
| Storage › Hot LRS Write Operations / Hot Read Operations | $0.05 / $0.004 per 10,000 |
| Storage › Queues v2 › Class 1 and Class 2 operations | $0.004 per 10,000 |
| Virtual Network › Private Link › Standard Private Endpoint | $0.01 per hour |
| Virtual Network › Private Link › Standard Data Processed (ingress, egress) | $0.01 per GB each way |
| Azure DNS › Private Zone / Private Queries | $0.50 per zone-month (first 25) / $0.40 per million |
| Log Analytics › Analytics Logs Data Ingestion | $2.76 per GB after 5 GB a month |
| Foundry Models › Azure OpenAI Media › Image 2 (Global): output / image input / text input | $30 / $8 / $5 per 1M tokens |
| Foundry Models › Azure OpenAI Media › Image-2.5-flare (Global): output / image input / text input | $30 / $8 / $5 per 1M tokens |
| Foundry Models › Azure Fal › Kling V3 Pro, audio on / audio off | $0.1848 / $0.1232 per second |
| Foundry Models › Azure Fal › LTX 2.5 Fast 720p / 1080p / 1440p / 4K | $0.09 / $0.13 / $0.19 / $0.30 per second |
| Foundry Models › Azure Fal › LTX 2.5 Pro 720p / 1080p | $0.12 / $0.17 per second |
| Foundry Models › Azure Fal › MiniMax H3 Max 480p / 768p / 1080p | $0.05 / $0.08 / $0.16 per second (Turbo is half price) |
| Azure Speech › Neural HD Text to Speech / S1 Neural Text To Speech | $22 / $15 per 1M characters |
| Bandwidth › Standard Data Transfer Out (Microsoft network routing) | First 100 GB a month free, then $0.087 per GB |

### Cost per production

| Production | Drafts | Finals | Video | Narration | Total |
|---|---|---|---|---|---|
| Vertical montage (Six Cities) | 72 × $0.0110 = $0.79 | 12 × $0.1685 = $2.02 | 36 s Kling = $6.65 | none | **$9.47** |

Totals use unrounded values, so a total can differ from the sum of its rounded parts by a cent.

Optional extras, priced per use:

| Extra | Usage | Cost |
|---|---|---|
| Motion test with LTX 2.5 Fast at 720p | 6 s | $0.54 |
| Final clip with LTX 2.5 Pro at 1080p instead of Kling | per second | $0.17 |
| Kling v3 Pro without native audio | per second | $0.1232 |
| Voiceover with three auditions, on the Neural HD meter | about 600 characters | $0.01 |

Video seconds drive the cost. Kling v3 Pro with audio is $11.09 a minute. At the default cap of 300 s a day
(`MAX_VIDEO_SECONDS_PER_DAY`), the most Kling can cost is $55.44 a day.

## 3. Cost drivers

| Rank | Line item | Monthly | Share | How to reduce it |
|---|---|---|---|---|
| 1 | Kling v3 Pro video | $53.22 | 55.7% | Keep the visualize-first gates: drafts, then an animatic, then video. Test motion with LTX 2.5 Fast at 720p ($0.09/s). Keep clips at 3–4 s and trim in the edit. Turn audio off ($0.1232/s) when you don't need sound effects. Lower `MAX_VIDEO_SECONDS_PER_DAY` |
| 2 | gpt-image-2 final frames | $16.18 | 16.9% | Refine only the picked drafts (the default). Use `quality=medium` for frames that won't be animated. Reuse finals across cuts |
| 3 | Private endpoints | $14.80 | 15.5% | A fixed cost, because storage public network access is disabled. Share one VNet and storage account across several apps if you run more than one |
| 4 | gpt-image-2.5-flare drafts | $6.34 | 6.6% | Ask for two variants per scene instead of three, and do one storyboard round when the brief is clear |
| 5 | Log Analytics | $2.76 | 2.9% | Within the 5 GB monthly free allowance when it's unused. Otherwise set a daily cap or sampling |

The top five are 97.6% of the total.

## 4. Changelog

### 2026-12-16 — Montage-only reference month

| # | Change | Before | After | Δ | Why |
|---|---|---|---|---|---|
| 1 | gpt-image-2.5-flare: 324 → 576 drafts | $3.57 | $6.34 | +$2.77 | The reference month is now 8 montages like One Week, Six Cities. The short-ad production type was removed, so the estimate rests only on the production in this repository |
| 2 | gpt-image-2: 60 → 96 final frames | $10.11 | $16.18 | +$6.07 | Same change of reference month |
| 3 | Kling v3 Pro: 176 → 288 s | $32.52 | $53.22 | +$20.70 | Same change of reference month |
| 4 | LTX 2.5 Fast: 24 s of tests → none; the row now covers all LTX 2.5 and MiniMax H3 deployments | $2.16 | $0.00 | −$2.16 | One Week, Six Cities used no LTX test clips. The models stay listed because they're deployed and billed per use |
| 5 | Azure Speech: 8,000 characters → none | $0.18 | $0.00 | −$0.18 | One Week, Six Cities has no voiceover. Speech stays listed because it's available |
| | **Net total Δ** | **$68.38** | **$95.58** | **+$27.20** | |

Decisions documented during this pass:

- The hosting assumptions (GB-s, executions, storage, logs, downloads) don't change, because the month still has 8
  productions.
- An LTX motion test and a voiceover are priced per use in §2 as optional extras, not in the total.

### 2026-12-16 — Initial estimate

| # | Change | Before | After | Δ | Why |
|---|---|---|---|---|---|
| 1 | Initial estimate: 14 line items for a reference month of 8 productions | — | $68.38 | +$68.38 | First BOM for the public release. Priced from the Azure Retail Prices API and calibrated with usage measured on two real productions |
| | **Net total Δ** | — | **$68.38** | **+$68.38** | |

Decisions documented during this pass:

- Image models are priced per token from measured averages, not per image, because gpt-image models bill by token
  and the count varies with size and quality.
- The estimate wasn't built in the Azure Pricing Calculator. The browser tools needed to drive it weren't available,
  and the calculator may not list Foundry partner video models yet. All rates come from the same Retail Prices API.
- Free grants for Functions, Log Analytics and egress aren't applied because they're shared per subscription or
  billing account. In an unused subscription they lower the total by $3.28.
- Storage is priced at the deployed SKU, Standard LRS, with lifecycle deletion after 30 days.
- The private endpoints stay in: the template disables storage public network access by design.
- Microsoft Defender for Cloud charges appeared in the subscription used for the measurements. They come from a
  subscription policy, not from this template, so they're excluded.

## 5. Reproducing this estimate

1. Open the [Azure Pricing Calculator](https://azure.microsoft.com/en-us/pricing/calculator/) and set **Currency**
   to USD.
2. Add each item with **Region** set to East US 2:
   - **Azure Functions**: Flex Consumption, on demand, 2,048 MB, 20,000 GB-s, 2,000 executions.
   - **Storage Accounts**:
     - Block Blob Storage, General Purpose V2, LRS, Hot, 10 GB, 20,000 writes, 100,000 reads.
     - Queue Storage, 1,000,000 operations.
   - **Private Link**: 2 endpoints × 730 hours, 10 GB inbound and 10 GB outbound.
   - **Azure DNS**: 2 private zones, 0.1 million queries.
   - **Azure Monitor**: Log Analytics, Analytics Logs, 1 GB a month.
   - **Azure OpenAI** (Foundry Models): gpt-image-2 and gpt-image-2.5-flare tokens from §2, if listed.
   - **Azure AI Speech** (optional): Neural HD text to speech, for any voiceover you add.
3. If the calculator doesn't list Kling v3 Pro, add it as a separate line: 288 seconds at the per-second rate in §2.
4. Sign in, select **Save estimate**, then **Export** or **Share**, and paste the share link into the header.
5. To re-check a rate, query the Retail Prices API, for example:
   `https://prices.azure.com/api/retail/prices?$filter=productName eq 'Azure Fal' and armRegionName eq 'eastus2'`
