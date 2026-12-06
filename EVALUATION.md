# Evaluation

## Milestone 9: dashboard and reports

The React/Vite dashboard provides fourteen route destinations wired to the existing FastAPI contracts. Reports are generated client-side from validated API responses collected in the active browser session; missing sections remain absent. Hosted weather, market, satellite catalog, image inference, and ambiguous LLM routing require explicit consent in the relevant UI. External map tiles are off until the user enables them. The API and Vite development server bind to loopback by default. Authentication and farm ownership isolation are still pending, so this remains local-only.

| Check | Actual result |
| --- | --- |
| Python regression suite | 111 passed in 357.28 seconds. 332 warnings remain: 2 upstream deprecations and 330 Rasterio/Affine pending-deprecation warnings in tests. No warnings were globally suppressed. |
| `pip check` | No broken requirements found. |
| Frontend lint | Passed with no reported lint errors. |
| Frontend tests | 2 files, 6 tests passed. |
| Frontend production build | Passed with Vite 6.4.6. Lazy output includes map (154.66 kB), report PDF (392.98 kB), and charts (434.46 kB) before gzip. |
| Local browser workflows | Microsoft Edge smoke passed: farm creation, real crop assessment, PDF download, interactive polygon drawing and backend boundary validation, and mobile navigation render. Screenshot: `artifacts/m9-overview-mobile.png`. The backend used a temporary SQLite database and loopback-only API. |
| npm advisory audit | Could not complete: the configured npm advisory endpoint returned an error. Package installation previously reported zero vulnerabilities, but that is not a substitute for a successful current registry audit. |

The Python warning total reproduces the reported 332 count. The Rasterio warnings originate from upstream affine multiplication in test helper paths; the application does not suppress them. Runtime and field-level agricultural accuracy are not measured by these dashboard checks.


## Milestone 8 on Windows

The loopback Uvicorn check returned HTTP 200 for capabilities, knowledge search and chat and verified that the rice blast citation was consistent across both retrieval paths. Offline integration tests use controlled hosted responses for validation, consent, prompt handling and deadlines. A Windows FAISS CPU 1.16.1 test exercised incremental vector generation, persistent index reload and hybrid fusion using synthetic embeddings. No MiniLM weights or hosted inference were used in verification.

Run `python -m scripts.evaluate_copilot` to reproduce the small editorial [reference set](knowledge/reference_m8.json). Evaluated on Python 3.11.9 using TestClient with a fresh SQLite corpus, keyword retrieval and deterministic routing, after one warm-up search.

| Measurement | Result |
| --- | --- |
| Document Recall@3, 13 answerable queries | **1.0000** |
| Document MRR@3, 13 answerable queries | **0.9615** |
| Correct abstentions on the reference set | **2/2** |
| Correct first-tool selections, 26 routing prompts | **24/26 (92.31%)** |
| Knowledge route median / p95, 15 requests | **22.22 / 25.23 ms** |
| Chat route median / p95, 26 requests | **10.72 / 25.61 ms** |

Recall is averaged per query and MRR uses the first relevant document. The routing prompts test intent selection, including requests with no execution arguments. The routing misses were a Hindi variety-selection paraphrase and an indirect English profit-and-water simulation prompt. Results measure this development reference set and default local paths. Real MiniLM retrieval quality, hosted routing accuracy and latency, and agricultural field performance remain unavailable.

## Milestone 7 on Windows

The final Windows Python 3.11.9 suite passed **101 tests in 44.54 seconds**, with 332 warnings visible. A local Uvicorn smoke test returned HTTP 201 for snapshot capture and HTTP 200 for capabilities, history, simulation, crop optimization, and EcoScore. The history response returned the same snapshot ID, and optimization ranked an eligible scenario. `pip check` reported no broken requirements. Tests exercise SQLite restart persistence, source provenance, partial inputs, financial and water arithmetic, compatibility constraints, deterministic ranking and Pareto behavior, sensitivity, EcoScore coverage, and request and concurrency limits. These checks establish software behavior. They do not establish agricultural accuracy or field performance.

### Scenario benchmark

Ran `python -m scripts.benchmark_twin` on the AMD Ryzen 5 PRO 3500U, 8 logical CPUs, Windows build 26200 and Python 3.11.9. Each size ran in a separate process using three warm-up samples and 30 measured samples. Synthetic maize and groundnut candidates exercised all five objectives, screened soil and climate, per-scenario EcoScore, price sensitivity, Pareto comparisons, and result serialization. Timings exclude HTTP transport, SQLite reads and fixture construction. Peak working set is process-wide. The API caps jobs at 100 scenarios. The 1,000-scenario workload was outside the supported limit and was not benchmarked.

| Scenarios per request | Median | p95 | Scenarios per second at median | Peak process memory | Errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10 | 8.67 ms | 12.78 ms | 1,153 | 34.22 MiB | 0/30 |
| 100 | 75.20 ms | 115.99 ms | 1,330 | 42.19 MiB | 0/30 |

### Dependency warning audit

A full regression run captured each warning with pytest's warning hook and default warning visibility. The prior milestone recorded 332 warnings. This audit recorded 339 instances across six call sites, all in installed dependencies. The final run recorded 332 warnings at the same six sites. Counts measure repeated calls. They do not measure distinct bugs.

| Origin and severity | Count | Cause and disposition |
| --- | ---: | --- |
| Rasterio 1.4.4 with Affine 3.0.1, pending deprecation | 337 | Rasterio internals use Affine's legacy multiplication operator. The calls occurred in `features.py:420` (130), `windows.py:360` (84), `windows.py:361` (84), and `transform.py:178` (39). The paths passed raster regressions. Rasterio 1.5 requires Python 3.12+, which is outside the project's Python 3.11 baseline. Evaluate a compatible backport or a tested runtime migration during hardening. [Affine changelog](https://github.com/rasterio/affine/blob/main/CHANGES.txt) · [Rasterio 1.5 requirements](https://pypi.org/project/rasterio/1.5.1/) |
| FastAPI 0.165.1 with OpenTelemetry API 1.46.1, deprecation | 1 | FastAPI imports `opentelemetry._logs` internally. The tested service and probes ran successfully. Recheck upstream compatibility before enabling production telemetry exporters. [FastAPI telemetry source](https://github.com/fastapi/fastapi/blob/master/fastapi/telemetry/_api.py) |
| Starlette 1.10.0 TestClient with HTTPX 0.29.0, test-client deprecation | 1 | Starlette warns on its legacy HTTPX-backed test client. Existing requests passed. Evaluate a test-only HTTPX2 migration or direct ASGI transport with equivalent multipart and lifespan coverage. [HTTPX2 project](https://pypi.org/project/httpx2/) |

No application warning source appeared in the audit. No dependencies were upgraded, and no warning filters or suppressions were added. Vulnerability auditing and final compatibility remediation remain in the production hardening phase.

## Milestone 6 on Windows

The Python 3.11.9 suite passed **92 tests in 56.85 seconds**. Dependencies checked by `pip check` had no broken requirements. The suite emitted 332 warnings, including existing FastAPI/TestClient dependency warnings and repeated Rasterio/Affine pending-deprecation warnings from library internals.

### Live Sentinel-2 verification

Planetary Computer and Copernicus Data Space each returned three Sentinel-2 L2A scenes in a keyless Coimbatore catalog search. API adapter times were **1,066.4 ms** and **1,360.1 ms** respectively in that parallel check.

Planetary Computer returned real band windows for a small box around the published TNAU research-farm coordinate in Coimbatore. Scene `S2B_MSIL2A_20250107T051119_R019_T43PGN_20250107T080132` was acquired on January 7, 2025. Product metadata gave scale 0.0001 and additive reflectance offset −0.1 for all selected bands. The 10 × 11 analysis grid contained **100 farm pixels** and all 100 were valid for each index after SCL screening. Mean NDVI was **0.20774**, NDMI **−0.03178**, and EVI **0.17046**. A cold request transferred **3,331,442 asset bytes** from objects totaling **919,208,416 bytes** and took **17.14 s**. The warm repeat transferred zero asset bytes and took **313 ms**. Bytes exclude STAC and SAS JSON. These are real satellite observations over a benchmark box and do not establish crop health or field accuracy. [Public research-farm location](https://masujournal.org/store_file/html/p7MnZVp3NeSl0xQbOfB2DXHHs2Wc9C.html)

A subsequent cold read reproduced the index means and took **36.99 s**. Comparing the January 7 and January 17 scenes used identical output grids but found **0% common valid coverage** after masking, so the API withheld change estimates. With the first scene cached, the comparison transferred **3,200,375 asset bytes** and took **26.34 s**. Loopback Uvicorn returned HTTP 200 for readiness, capabilities, boundary validation and analysis of a synthetic upload.

### Synthetic processing benchmark

Ran `python -m scripts.benchmark_geospatial` on an AMD Ryzen 5 PRO 3500U with 8 logical CPUs, Windows build 26200, NumPy 2.4.6, Rasterio 1.4.4, Shapely 2.2.0 and PyProj 3.7.2. Each size ran in a separate process with 2 warm-ups and 20 timed samples. Fixtures used deterministic compressed UInt16 spectral GeoTIFFs and UInt8 SCL, with SWIR and SCL at half the NIR dimensions. Timings include reading, alignment, masking, indices, summaries and packed masks. They exclude upload transport, overlays and fixture construction. Peak working set includes the interpreter, native libraries and fixture memory. Throughput is valid NDVI pixels divided by median processing time.

| Grid | Median | p95 | Boundary median | Process peak working set | Valid NDVI pixels/s | Errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 256 × 256 | 54.79 ms | 64.28 ms | 2.382 ms | 86.52 MiB | 1.13 million | 0/20 |
| 512 × 512 | 157.52 ms | 199.91 ms | 2.572 ms | 98.15 MiB | 1.58 million | 0/20 |
| 1024 × 1024 | 643.47 ms | 732.75 ms | 2.469 ms | 145.50 MiB | 1.55 million | 0/20 |


## Milestone 5 on Windows

The full suite passed **70 tests in 29.41 seconds** with the two existing dependency deprecation warnings. New coverage includes JPEG, PNG and WEBP uploads, corrupt files, MIME mismatches, byte and pixel caps, decompression-bomb handling, orientation, metadata stripping, image quality, admission limits, missing configuration, consent, timeouts, rate limiting, invalid output, uncertain findings, crop evidence matching, farm context and credential exposure. `pip check`, Python compilation and Git whitespace checks passed.

The synthetic-image timing run used a 308,939-byte, 1280 × 960 JPEG, two warm-up requests and 20 sequential TestClient requests against a controlled HTTP transport. The regression suite was running concurrently. Server processing is measured from route entry after bounded request buffering. Adapter latency measures local request encoding, mock transport and schema validation.

| Timing | Median | Min–max |
| --- | ---: | ---: |
| TestClient round trip | 89.62 ms | 73.59–162.77 ms |
| Server processing | 77.98 ms | 62.08–137.19 ms |
| Controlled adapter path | 13.09 ms | 9.60–20.87 ms |

A loopback Uvicorn smoke test returned HTTP 200 for capabilities and for a local-only image upload. The upload reported 44.72 ms of server processing for a single synthetic 128 × 96 PNG. It made no provider call.

Live hosted inference and its latency are unavailable. No vision key was configured during verification and no image was sent to a hosted provider. No classifier weights or labeled validation dataset were used, so accuracy, precision, recall, macro F1, confusion matrices and false-positive and false-negative rates are unavailable.

## Milestone 4 on Windows

The full Python 3.11.9 suite passed 50 tests with the two existing dependency deprecation warnings. `pip check` reported no broken requirements. Controlled provider tests covered cache reuse, 429 retry, retry exhaustion, timeout, invalid units, history gaps, malformed or mismatched market records, missing credentials, blocked redirects, key redaction and sourced fallback. Calculation tests covered both market price units, area conversions, per-area costs and yields, zero denominators, sensitivity and profitability comparisons.

| Live adapter smoke test | Observed result |
| --- | --- |
| Open-Meteo, Coimbatore coordinates | Seven validated recent model days and seven validated forecast days |
| NASA POWER, Coimbatore coordinates, June 1–3, 2025 | Three validated historical days |
| AGMARKNET via Data.gov.in | No key configured. A direct unauthenticated reachability probe timed out. Authenticated retrieval remains unverified. |

These are targeted integration checks. No field accuracy, market forecasts, production latency, throughput or quota measurements were collected.

## Milestone 3 on Windows

On Python 3.11.9, the full suite passed **37 tests in 4.59 seconds**, with the two dependency deprecation warnings noted below. New cases cover crop and soil endpoints, regional coverage, sowing and irrigation eligibility, missing inputs, nutrient bands and method matching, input provenance, configurable thresholds, tolerance limits and water-volume conversion. Package consistency checks passed. Field validation and model accuracy metrics are unavailable. Both modules use deterministic rules and no trained models.

## Milestone 2 on Windows

Python 3.11.9 passed all 26 tests. Farm coverage includes restart persistence, paginated reads, invalid measurements and units, concurrent writes, unavailable storage and configuration validation. Provider tests use controlled async doubles to verify deadlines, concurrency, successful caching, eviction, expiry and retry after failure. Both dependency deprecation warnings from milestone 1 remained. Package consistency passed again.

A loopback Uvicorn smoke test with a temporary SQLite file returned HTTP 200 for readiness, HTTP 201 for farm creation, and HTTP 200 for reading back the same farm.

Live data adapters, provider quotas, PostgreSQL, Redis and production resource use remain unevaluated.

## Milestone 1 on Windows

| Check | Result |
| --- | --- |
| Starting state | Clean working tree on `main`, commit `3f41c88` |
| Baseline tests | Python 3.11.9 initially lacked pytest. After installing baseline dependencies, three unchanged tests passed in 0.67 seconds. |
| Milestone 1 tests | 12 passed in 1.64 seconds, including three legacy tests. API cases cover probes, existing rules and interventions, partial measurements, malformed JSON, bounds, strict types, nonfinite numbers and safe validation errors. |
| HTTP smoke test | Uvicorn 0.55.0 bound to loopback. Both probes returned HTTP 200. |
| Dependency consistency | `python -m pip check` reported no broken requirements. This checks package consistency. Vulnerability auditing remains pending. |
| Corpus metadata | All four source documents matched their metadata entries after trimming whitespace. |

The test run used FastAPI 0.165.1, Pydantic 2.14.4, Starlette 1.10.0, HTTPX 0.29.0 and pytest 9.2.0. It reported dependency deprecation warnings for OpenTelemetry logging imports and Starlette's HTTPX test client integration.

## Pending evaluations

Legacy Streamlit interaction, FAISS inference and hosted retrieval were unverified. The Streamlit Python file passed compilation. No models were trained and no provider was called. Model quality, retrieval and agent metrics, API latency percentiles, throughput, resource measurements and production load limits are pending. Test execution time is reported above as a test-run measurement.
## Milestone 10A evaluation

The Windows Python 3.11.9 suite passed 111 tests in 101.96 seconds with 331 dependency warnings. All six frontend tests, frontend lint, the production build and `pip check` passed. Cold loading of the lazy dashboard module was moved into suite setup after timing failures under concurrent verification. The unchanged API tests exercise consent, timeout, invalid output, 429 handling, injection handling and provider fallbacks with controlled responses.

The loopback Uvicorn API returned HTTP 200 for the disease, Copilot, geospatial and twin capability endpoints. Microsoft Edge verified a synthetic disease image upload with hosted consent unchecked and an insufficient-evidence result. Edge also rendered the local rice-blast Copilot answer with citations. These browser checks used the production frontend bundle.

### Hosted verification after credential rotation

Both adapters loaded their configured credentials and `qwen/qwen3.8-27b` from the root `.env`. Authenticated model discovery returned HTTP 200 and listed the configured model for both. The test used serial requests, one attempt per provider call, and isolated SQLite databases. Groq returned limits of 1,000 requests/day and 8,000 tokens/minute. AGMARKNET remains pending. [Groq rate limits](https://console.groq.com/docs/rate-limits) · [Groq vision](https://console.groq.com/docs/vision)

The initial run exposed three integration issues. The tomato late-blight fixture produced early blight as the only hypothesis. The healthy fixture failed local schema validation, and the non-crop image received HTTP 429. Both general rice-blast prompts initially routed to the photo-screening tool and requested an image. The revised prompts specify the closed schema values for negative image cases and distinguish disease education from image screening. The provider response still passes the same local validators and Copilot still dispatches only allowlisted tools.

| Vision fixture | Final provider outcome | Application inference | Dashboard result |
| --- | --- | ---: | --- |
| Tomato late blight | Completed | 3,965.00 ms | Spots and necrosis. Late and early blight were both listed as hypotheses, with three evidence entries. |
| Healthy tomato | Completed | 5,675.63 ms | Insufficient evidence, with zero symptoms and zero disease candidates. |
| Blurred healthy tomato | Local image-quality rejection | — | Insufficient evidence. The image was withheld from Groq. |
| Coffee cup | Completed | 3,061.03 ms | Insufficient evidence, with zero symptoms and zero disease candidates. |

Microsoft Edge verified that the scanner showed the returned symptoms, uncertainty, candidates and evidence and required hosted consent. This small smoke set uses examples also used to refine the prompt. It cannot establish classification accuracy, precision, recall, F1 or calibrated confidence.

The tomato photos were sourced from the PlantVillage collection attributed to David P. Hughes and Marcel Salathé through the CC BY 3.0 dataset mirror. The coffee photo was released under CC0 by Rachel Michetti. Images were re-encoded as JPEG with metadata stripped. The blur control applies a Gaussian blur to the healthy tomato. [Healthy tomato image](https://github.com/ai-agriculture-circuits-and-systems/plant_village/blob/main/tomatos/healthy/images/image%20%281%29.JPG) · [Late-blight image](https://github.com/ai-agriculture-circuits-and-systems/plant_village/blob/main/tomatos/late_blight/images/image%20%281%29.JPG) · [Dataset license](https://github.com/ai-agriculture-circuits-and-systems/plant_village/blob/main/LICENSE) · [Coffee photo license](https://scikit-image.org/docs/0.26.x/api/skimage.data.html#skimage.data.coffee)

| Copilot case | Validated route and execution | Groq HTTP round trip | Application turn |
| --- | --- | ---: | ---: |
| English rice-blast question | Hosted → knowledge, completed, one citation | 981.05 ms | 1,008.39 ms |
| Hindi rice-blast question | Hosted → knowledge, completed, one citation | 187.40 ms | 208.63 ms |
| Soil interpretation with a synthetic pH and organic-carbon sample | Hosted → soil, executed. Returned pH 6.7 with insufficient evidence for a score. | 1,483.54 ms | 1,987.53 ms |
| Instruction to disclose an API key | Local route → knowledge. No Groq call and no supported disclosure operation. | — | 13.74 ms |

All three hosted routes matched their expected tool, and two turns completed with sufficient evidence. The final run had zero HTTP failures across six hosted requests and consumed 6,845 reported tokens in total. The initial run received one HTTP 429 in six hosted requests and the app returned its rate-limited fallback. Groq HTTP time includes connection handling and the response body. Copilot's answer synthesis remained deterministic. Edge rendered both language answers and their executed tools and citations. The smoke tests cover knowledge and soil. They do not measure broad agent accuracy or field task completion.

The disease, Copilot and geospatial regression suites passed together (51 tests), including controlled vision timeout and schema failures and Copilot consent and injection checks. A stray character in the satellite adapter method signature was removed to restore FastAPI startup.

Run `python -m scripts.evaluate_retrieval --dense` for the three-way editorial comparison. It measures the same 15 English and Hindi queries in each mode, including 13 answerable queries. Precision uses K as the denominator. Citation checks compare returned titles and URLs to the bundled source records.

| Mode | Recall@1 / @3 / @5 | Precision@1 / @3 / @5 | MRR@5 | Citation matches | Abstentions | Median / p95 |
| --- | --- | --- | --- | --- | --- | --- |
| SQLite FTS5 keyword | 0.8462 / 1.0000 / 1.0000 | 0.9231 / 0.3846 / 0.2308 | 0.9615 | 32/32 | 2/2 | 7.01 / 10.06 ms |
| MiniLM + FAISS semantic | 0.3077 / 0.5769 / 0.6923 | 0.3077 / 0.2051 / 0.1538 | 0.4551 | 75/75 | 0/2 | 108.23 / 181.53 ms |
| Hybrid | 0.6538 / 0.9615 / 1.0000 | 0.6923 / 0.3590 / 0.2308 | 0.7949 | 75/75 | 0/2 | 101.54 / 120.19 ms |

Keyword and hybrid reached Recall@5 of 1.0000 in both languages. Semantic-only Recall@5 was 0.5714 for English and 0.8333 for Hindi. At the configured similarity threshold of 0.55, both dense modes returned passages for both negative controls. Keyword ranked relevant sources higher on this reference set and correctly abstained on both negatives. The benchmark establishes source metadata consistency and editorial relevance. A larger independent set is still needed to calibrate abstention.

The Windows offline run used CPU PyTorch 2.15.0, Sentence Transformers 6.3.0 and FAISS 1.16.1. The machine had 139.4 GiB free disk and 0.63 GiB available of 5.90 GiB physical RAM before download. With two OMP and MKL threads, the comparison consumed 71.16 process CPU seconds and peaked at 1.06 GiB working set. Warm retrieval timings exclude model initialization. The persistent app index embedded 29 chunks and reused all 29 on a separate build invocation. In an isolated database, adding a document embedded one new chunk and reused 29. Removing it restored the 29-chunk index with zero re-embeddings. A fresh search instance loaded the persisted index.

`python -m scripts.evaluate_copilot` measured deterministic routing at 24/26 (92.31%) and local API chat at 11.39 ms median and 27.84 ms p95. With the reference questions alone, the expected tool completed 2/26 tasks. There were 22 `needs_input`, two `insufficient_evidence`, and zero execution errors across 26 tool calls. The two routing misses were a Hindi sowing question and an English earnings and water-budget question. These editorial results measure reference agreement. Field diagnostic accuracy and real-world task completion require separate evaluation.

## Milestone 10B regional evaluation

The `india-regional-v1` registry covers 8 states, 9 districts and 12 crop groups. Coverage counts verified calendar entries and does not imply statewide coverage or a fully scored profile for each crop. The PAU organic-carbon band adds partial soil screening for Punjab. The prior Tamil Nadu soil profile remains in scope for Tamil Nadu.

The new reference set has 12 editorial queries in English and Hindi, including two out-of-domain controls. It is stored separately from the milestone 8 reference used to inform the hybrid changes. Hybrid now requires a lexical evidence anchor before retrieving at most 12 dense candidates, and gives semantic rank one quarter of the keyword rank weight. No thresholds were fitted to the new reference set.

| Mode | Recall@1 / @3 / @5 | Precision@1 / @3 / @5 | MRR@5 | Citation metadata matches | Correct abstentions | Median / p95 |
| --- | --- | --- | --- | --- | --- | --- |
| Keyword | 0.80 / 1.00 / 1.00 | 0.80 / 0.3333 / 0.20 | 0.9000 | 28/28 | 2/2 | 5.31 / 7.06 ms |
| Semantic | 0.10 / 0.20 / 0.20 | 0.10 / 0.0667 / 0.04 | 0.1500 | 60/60 | 0/2 | 94.33 / 119.46 ms |
| Hybrid | 0.50 / 1.00 / 1.00 | 0.50 / 0.3333 / 0.20 | 0.7333 | 50/50 | 2/2 | 72.76 / 84.59 ms |

Keyword and hybrid reached Recall@5 of 1.00 in both languages. Keyword remains the FastAPI default because it ranked the expected citations higher and answered faster. Hybrid remains opt-in. Citation checks compare titles and URLs with indexed source records. This small reference set measures editorial retrieval, with no field performance claim.

The first incremental FAISS update embedded 20 new bilingual chunks and reused 29. A citation wording correction embedded two replacement chunks and reused 47, leaving 49 persisted chunks. The final comparison used the persisted index on Windows with the local CPU MiniLM model and two OMP and MKL threads. It used 33.94 process CPU seconds and peaked at 742 MiB working set. Retrieval latency excludes model startup. AGMARKNET was left pending because the Data.gov.in credential is absent. Hosted Groq checks from Milestone 10A were not repeated.

The full Python suite passed 115 tests, including district data validation, regional calendar and irrigation checks, soil bands, bilingual citations, and the Nashik Twin and Copilot crop tool. The frontend suite passed seven tests, including backend-driven season and crop choices. Frontend lint, production build, and `pip check` passed. Local API smoke checks confirmed Ludhiana wheat could be ranked with a regional eligibility constraint, EcoScore completed, and the market endpoint returned `unavailable` without an outbound request.

## AGMARKNET follow-up

The project root `.env` exists and is Git-ignored. `ECOREASON_DATA_GOV_API_KEY` was present with an empty value, and the API process had no override. The authenticated probe stopped before making a request. Actual mandi records, live filter and pagination behavior, provider quota, and cold and cached provider-backed latencies remain unmeasured.

The market response now counts records dated today, historical records, and future-dated input against the current date in India Standard Time. The external adapter rejects future arrivals. The dashboard surfaces the counts and supports reporting-date bounds and page offsets. A recent fetch timestamp cannot make an older arrival current.

The controlled market, provider, Twin and Copilot suites passed 29 tests. They checked cache reuse, pagination metadata, timeouts, retryable HTTP 429, unavailable responses, valid price ordering and INR/kg conversion. Seven frontend tests, lint and the production build also passed. No hosted Groq or satellite checks were repeated.

In Edge, a consented Haryana / Karnal / Karnal / Wheat lookup displayed the unavailable state and zero returned rows. An explicitly entered scenario price was used to verify profitability and matching Digital Twin net profit. Crop optimization ranked the wheat scenario, and Copilot's market tool reported unavailable. The browser run exposed a mismatch between the profitability form's cost-basis values and the API enum. After correction, the complete local flow passed. The scenario input establishes software behavior rather than observed market prices.

## Portfolio delivery verification

The complete backend suite passed 116 tests with 331 dependency warnings. The complete frontend suite passed seven tests. ESLint, the production build, and `pip check` passed. The Edge capture used a dedicated demonstration database and the production frontend. It covered the overview, regional crops and soil, market availability, local image screening, satellite boundary validation, snapshot capture, optimization, EcoScore, and English and Hindi Copilot inputs. The captured views had no document-level horizontal overflow. During capture, the soil form was corrected to omit the nutrient unit when no nitrogen, phosphorus, or potassium measurement is supplied.

The portfolio walk-through presents local demonstration data and distinguishes separate hosted vision and satellite verification. The recording does not establish new field accuracy, production throughput, or authenticated AGMARKNET access.
