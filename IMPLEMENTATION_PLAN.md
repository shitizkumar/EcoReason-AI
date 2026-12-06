# EcoReason AI 2.0 implementation plan

## Repository audit

The starting point was commit `3f41c88` on `main`, with a clean working tree and no divergence reported against the local `origin/main` ref. The Windows project environment uses Python 3.11.9. See [Evaluation](EVALUATION.md) for the baseline and verification.

| Area | Assessment |
| --- | --- |
| `app.py`, `conversation.py`, `models.py` | Streamlit extracts a small set of English measurements with regex, stores state and history per session, asks for missing fields, then runs assessment, retrieval and recommendations. The parser misses signed temperatures and does limited unit interpretation. Pydantic copying bypasses validation on memory updates. Chat history is unbounded and analysis rendering is duplicated. |
| `reasoning.py`, `recommender.py` | Three explainable ecological risk rules and their curated interventions are reusable for the legacy API. Thresholds are hardcoded and lack district, crop and validation context. |
| `data/` | Three relationship records and three intervention records are useful seed material. The runtime uses Python rules and intervention mappings instead. Evidence IDs lack a catalog mapping them to primary sources. |
| `rag.py`, `rag_faiss.py`, `build_index.py` | Multilingual MiniLM embeddings are normalized and searched with FAISS inner product. The checked-in index is small. Building it encodes whole files. Retrieval has no relevance gate or index manifest to verify the embedding model and metadata pairing. A model instance is created per Streamlit session that reaches retrieval. The hosted model is hardcoded and live availability was unverified. |
| `knowledge/` | Four short FAO/IPCC summaries with links and paired index metadata. These serve as seed documents. They provide no labeled training data or coverage claim for Indian agronomy. |
| Legacy security and failures | Chat and document text entered HTML templates. Retriever construction was outside the failure handler and a missing key could interrupt assessment. Hosted request errors were displayed verbatim. Retrieved text shares the hosted input with instructions. Use only application-controlled FAISS artifacts. |
| Dependencies and automation | The original requirements are unpinned and bundle lightweight rules with the Torch-based embedding stack. CI installs Pydantic and pytest and runs three rules tests covering soil/water, habitat and normal conditions. Baseline coverage excludes parsing, recommendations, retrieval and providers. README referenced Docker files absent from the tree. The environment template was empty. |

## Architecture and dependencies

Build a modular monolith with FastAPI as the transport and deterministic domain functions underneath it. Keep Pydantic at data boundaries and place provider and persistence adapters behind interfaces when callers exist. Use an async HTTP client for provider calls, bounded offloading for CPU work and application-owned client and model lifecycles. Keep Streamlit available as a legacy entry point. React/Vite will consume the versioned API.

Use SQLite locally and design repository operations for a future PostgreSQL adapter. Start with a bounded local cache and introduce Redis when shared caching is needed. Keep FAISS and SentenceTransformers in the retrieval workload. Evaluate NetworkX for evidence navigation and LangGraph for workflows that benefit from explicit state. Introduce scikit-learn or XGBoost only after data validation supports a meaningful training and evaluation protocol.

## Ordered milestones and acceptance criteria

| Milestone | Acceptance criteria |
| --- | --- |
| 1. Audit and foundation | Record baseline. Launch a lightweight FastAPI app with probes and validated access to the existing environmental assessment and intervention rules. Verify the legacy rules and API integration on Windows. |
| 2. Contracts and adapters | Define unit-aware farm and provenance contracts. Add environment settings, transactional SQLite, paginated repositories and bounded provider caching. Verify persistence and controlled adapter failures. |
| 3. Crop and soil | Rank supported Indian crop/season combinations with traceable suitability components. Report soil status from measured values, test threshold boundaries and mark unsupported regions and measurements. |
| 4. Climate and market | Open-Meteo and NASA POWER adapters verified live. Deliver attributed weather windows, configurable heuristic screening, a gated AGMARKNET adapter, user-supplied historical prices and unit-normalized scenario economics. Authenticated Data.gov.in verification remains blocked by credentials. |
| 5. Disease screening | Implement bounded multipart upload, CPU preprocessing, optional Groq screening and a curated condition catalog. Verify image, provider and privacy behavior using controlled responses. Live inference and diagnostic accuracy require separate approval and evidence. |
| 6. Geospatial | Deliver bounded farm geometry, windowed Planetary Computer Sentinel-2 retrieval, optional Copernicus catalog fallback, advanced GeoTIFF uploads, masked indices and temporal comparison. Record real Indian imagery and synthetic performance measurements separately. |
| 7. Farm twin, optimization and EcoScore | Implement immutable SQLite snapshots with provenance, scenario overrides and baseline comparisons, five-objective deterministic rankings, Pareto and weight sensitivity, and completeness-gated EcoScore. The engine uses local deterministic calculations. Deployment, field validation and provider checks remain gated below. |
| 8. Retrieval and copilot | Deliver incremental SQLite FTS5 and optional offline FAISS, cited bilingual summaries, an agricultural relationship graph, and a bounded supervisor for eleven existing tools. Evaluate keyword retrieval and local routing on a documented reference set. Hosted and real-model embedding quality remain unverified. |
| 9. Dashboard and reports | Implemented: fourteen responsive dashboard destinations use the existing versioned API, and session-scoped PDF reports include only validated results collected in the browser. Frontend unit tests and production build pass. End-to-end browser smoke verification is recorded in [Evaluation](EVALUATION.md); production access control remains a release blocker. |
| 10. Production Hardening and Real-World Validation | Close the acceptance gates below, record actual provider and evaluation results, and exercise CI, frontend production builds and optional Docker packaging. Public deployment requires verified access controls and isolation. |

Milestone 10A covers configured AI providers and model evaluation. The local CPU model and persistent FAISS index are provisioned. The software checks and editorial comparison are recorded in [Evaluation](EVALUATION.md). Dense retrieval returned results on both negative controls, so the abstention acceptance gate remains open. Both configured Groq credentials received HTTP 401 from authenticated model discovery. The hosted gate remains open pending successful discovery and a free-tier inference run.

## Production Hardening and Real-World Validation

Milestone 7 proceeds with the existing deterministic services and local development architecture. Preparation can run alongside milestones 8–9, with verification and release sign-off in milestone 10. Use Windows-compatible, CPU-friendly implementations and free services. Preserve the existing regression suite. Update [Evaluation](EVALUATION.md) with measured results, blockers and known limitations as each gate closes.

| Workstream | Schedule and current status | Acceptance gate |
| --- | --- | --- |
| Dependency deprecations and vulnerability auditing | Initial attribution in milestone 7. Recheck the Windows-compatible dependency matrix before delivery. | Reproduce and attribute each warning. Upgrade or migrate to supported APIs where feasible, run the full regression and vulnerability checks, and document upstream blockers. Preserve warning visibility and avoid global suppression. |
| Live Groq vision inference | Prepare labeled probes and expected outcomes during milestone 8. Live verification awaits an approved free-tier account, a supported model and consented, labeled images. | Exercise the production request path with labeled examples, document provider/model, rights, latency, failures and observed results. Evaluate diagnostic metrics only on an appropriate independent labeled set. |
| Live AGMARKNET | The application reads the root `.env` and process environment. The latest verification found an empty `ECOREASON_DATA_GOV_API_KEY`. | Controlled checks cover filtering, pagination, cache reuse, timeouts, rate limits and unavailable responses. Authenticated records, provider quota and cold/cache timing remain pending until the application can load a non-empty credential. |
| Regional registry | Milestone 10B publishes 9 district calendars across 8 states, including the Coimbatore pilot. | District evidence, supported seasons and water regimes are stored in the versioned registry. Numeric suitability remains limited to verified profiles. See [Data sources](DATA_SOURCES.md) and [Evaluation](EVALUATION.md). |
| Satellite mosaics | Prototype after milestone 8 and verify in milestone 10 where feasible. Live retrieval currently requires a single covering scene. | Demonstrate bounded alignment and mosaicking with cloud/NoData masks, deterministic overlap rules, coverage reporting and enforced memory/transfer budgets. Exercise a real Indian farm spanning two tiles, or document the feasibility blocker and partial coverage explicitly. |
| Distributed caching | Introduce before multi-worker deployment and test in milestone 10. The cache is currently process-local. | Add a Redis-compatible adapter with TTL, scoped keys, safe serialization, bounded failures and a local fallback. Verify multi-worker reuse and outage behavior without adopting paid infrastructure. |
| Reproducible agricultural evaluation | Version datasets, evidence and evaluation splits during milestones 8–9. Run available evaluations before delivery. | Record licenses, completeness and the exact run conditions. Report software correctness tests, agricultural metrics from labeled examples, and independent field validation as distinct evidence. Split by geography, farm, leaf or date as appropriate. Report unavailable field or labeled evaluations without substituting synthetic metrics. |
| Authentication and farm isolation | Design before dashboard integration. Implement and test before public deployment. The current API is intended for local use. | Verify authentication, Argon2id password hashing, authorization, farm ownership checks across every farm-linked route, scoped rate limiting, and revocable/expiring sessions. Test cross-account denial, credential handling and session lifecycle. Block public deployment until verified. |

Final acceptance reviews every gate against measured evidence. Credential- or field-data-dependent gates remain open while their prerequisites are unavailable. Any change to the final acceptance scope requires explicit approval.

## Data gates, risks and blockers

- Acquire district/season agronomy evidence and soil methods before publishing localized thresholds. Track data origin, units, geography, date, measurement method and licensing. Generic datasets cannot substantiate nationwide performance.
- Confirm Data.gov.in credentials, entitlement, quota, feed ordering and archive coverage before relying on the mandi feed. Open-Meteo open access is restricted to non-commercial use. Unavailable or partial provider selections surface in API results.
- The regional crop registry separates reusable numeric crop profiles from district-specific calendars and practices. Milestone 10B adds 8 district entries and a partial Punjab soil profile. Remaining work includes seasonal re-verification and extending numeric and soil profiles where compatible evidence exists.
- Before training or evaluating a local disease classifier, confirm dataset version, license and class counts. Group by physical leaf during split and reserve Indian field images grouped by farm or capture campaign for independent evaluation. Include healthy plants, nutrient stress, environmental injury and unknown cases.
- Confirm hosted vision model access and cost before use. Collect expert-reviewed and rights-cleared evaluation images before claiming diagnostic performance. Keep uploaded images transient unless storage is explicitly authorized.
- For Sentinel-2, confirm imagery access, acquisition date, cloud masks, band scaling, grid alignment and CRS. Use user-supplied real bands where live access is unavailable.
- Geospatial follow-up includes scheduled time series, multi-tile mosaics, optional authenticated Copernicus assets, and field validation. The current service analyzes one covering Planetary Computer scene and compares two compatible dated scenes or uploads.
- A released farm service needs authorization, isolation, shared quota controls and other operational limits. The current platform supports local development.
- Provider quotas, missing history, uncertain data rights and CPU memory pressure can constrain coverage. Record unavailable evaluations explicitly and choose validation splits that respect time, location and farm grouping where applicable.
