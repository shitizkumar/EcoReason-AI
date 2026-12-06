# EcoReason AI 2.0

EcoReason AI is a local agricultural decision-support application for Indian farms. It combines district crop calendars, soil and weather screening, satellite imagery, farm scenarios, and an English–Hindi Copilot. The dashboard presents the source, date, and uncertainty behind each assessment.

![EcoReason AI overview with a demonstration farm](docs/screenshots/01-dashboard.png)

## The agricultural problem

Crop planning requires evidence that often lives in separate district publications, laboratory reports, weather feeds, satellite catalogs, and market records. These sources differ in units, freshness, and geographic coverage. Farmers and advisers need to see where the sources agree, where farm inputs are missing, and which conclusions the available evidence supports.

EcoReason AI connects these sources through validated API contracts. It combines deterministic screening with optional hosted vision and tool routing, local retrieval with citations, and a scenario model whose inputs remain visible to the user.

## Capabilities

- **Regional crop and soil intelligence** compares district sowing seasons and irrigation requirements, then applies documented soil and crop profiles where available.
- **Climate and market intelligence** screens forecast or supplied weather observations, summarizes NASA POWER history, and reports the arrival dates and units of mandi records where available. Profitability uses explicitly supplied assumptions.
- **Crop disease screening** checks image quality locally, sends a sanitized image to Groq with explicit consent, and matches validated model findings to curated evidence.
- **Sentinel-2 intelligence** validates farm boundaries, discovers scenes and processes aligned band windows to compute NDVI, NDMI, and EVI.
- **Digital Twin and optimization** save farm snapshots and compare what-if scenarios using explicit economics, resource assumptions, regional eligibility, and EcoScore.
- **Agricultural Copilot and reports** use an allowlisted tool dispatcher, bilingual results, citation-backed knowledge retrieval, and browser-generated PDF reports.

## Architecture

```mermaid
flowchart LR
    UI["React dashboard"] --> API["FastAPI and Pydantic"]
    UI --> PDF["Browser PDF reports"]
    API --> Farm["Farms and snapshots"]
    Farm --> DB[("SQLite")]
    API --> Rules["Agronomy, climate, market and scenario services"]
    Rules --> Registry["Versioned district registry"]
    API --> Geo["Sentinel-2 discovery and raster analysis"]
    API --> Vision["Consent-gated vision screening"]
    API --> Copilot["Copilot tool dispatcher"]
    Copilot --> Rules
    Copilot --> KB["Local knowledge retrieval"]
    KB --> Index[("FTS5 and optional FAISS")]
    Rules --> HTTP["Bounded HTTPX provider adapters"]
    Geo --> HTTP
    Vision --> HTTP
    Copilot --> HTTP
```

### Agentic AI workflow

```mermaid
flowchart LR
    Q["Hindi or English request"] --> Intent["Explicit tool or local intent match"]
    Intent -->|Ambiguous with consent| Route["Optional Groq JSON route"]
    Intent -->|Known intent or fallback| Validate["Allowlisted tool validation"]
    Route --> Validate
    Validate --> Check["Validate tool inputs and provider consent"]
    Check --> Run["Execute bounded application tools"]
    Run --> Answer["Deterministic answer, status and citations"]
```

### Retrieval pipeline

```mermaid
flowchart LR
    Sources["Curated bilingual summaries and source metadata"] --> Chunks["Normalize, chunk and deduplicate"]
    Chunks --> FTS[("SQLite FTS5")]
    Chunks --> Embed["Optional local MiniLM CPU embeddings"]
    Embed --> FAISS[("Persistent incremental FAISS index")]
    Query["Knowledge query"] --> FTS
    FTS --> Rank["Keyword ranking and lexical evidence gate"]
    FAISS -->|Opt-in hybrid| Rank
    Rank --> Evidence["Source-linked passages or insufficient evidence"]
```

Keyword retrieval is the default. The opt-in hybrid pipeline uses lexical evidence before consulting its dense index. The model and index can be provisioned locally.

### Satellite workflow

```mermaid
flowchart LR
    Boundary["Validate GeoJSON boundary"] --> Consent["Confirm catalog consent"]
    Consent --> STAC["Discover Sentinel-2 L2A scenes"]
    STAC --> Read["Read bounded Planetary Computer band windows"]
    Read --> Align["Align bands and mask invalid or cloudy pixels"]
    Align --> Compute["Calculate NDVI, NDMI and EVI"]
    Compute --> Render["Show coverage, provenance, overlays and comparisons"]
```

See [architecture details](ARCHITECTURE.md) for service boundaries, cache behavior, provider constraints, and isolation limitations.

## Dashboard

| Crop intelligence | Crop disease screening |
| --- | --- |
| ![Crop recommendation with regional evidence](docs/screenshots/02-crop-soil-intelligence.png) | ![Crop disease scanner with local screening](docs/screenshots/04-disease-detection.png) |
| **Satellite intelligence** | **Agricultural Copilot** |
| ![Satellite boundary tools](docs/screenshots/05-satellite-intelligence.png) | ![Copilot with sourced agricultural evidence](docs/screenshots/08-ai-copilot.png) |

More views: [climate and market](docs/screenshots/03-climate-market.png), [Digital Twin](docs/screenshots/06-digital-twin.png), [optimization](docs/screenshots/07-crop-optimization.png), and [mobile dashboard](docs/screenshots/09-mobile-dashboard.png).

The screenshots use a demonstration farm. Optional services show the results available in the recorded session. The disease screenshot uses local preflight, and the market feed remains unverified.

## Regional coverage

The `india-regional-v1` registry covers **8 states, 9 districts, and 12 crop groups**. Coverage means at least one sourced crop calendar in a district. Numeric profiles have narrower coverage.

| State | Verified districts |
| --- | --- |
| Uttar Pradesh | Agra, Hardoi |
| Uttarakhand | Haridwar |
| Punjab | Ludhiana |
| Haryana | Karnal |
| Rajasthan | Kota |
| Madhya Pradesh | Dewas |
| Maharashtra | Nashik |
| Tamil Nadu | Coimbatore |

Crop groups include wheat, rice, sugarcane, mustard, potato, maize, cotton, soybean, groundnut, chickpea, millets, and onion. See [district references and applicability](DATA_SOURCES.md#milestone-10b-district-registry).

## Evaluation

The regional retrieval benchmark used **12 editorial queries in English and Hindi**, including two out-of-domain controls. Warm timings exclude model startup.

| Retrieval mode | Recall@1 | Recall@5 | MRR@5 | Correct abstentions | Median / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Keyword | 0.80 | 1.00 | 0.9000 | 2/2 | 5.31 / 7.06 ms |
| Semantic | 0.10 | 0.20 | 0.1500 | 0/2 | 94.33 / 119.46 ms |
| Hybrid | 0.50 | 1.00 | 0.7333 | 2/2 | 72.76 / 84.59 ms |

| Check | Observed result | Evidence scope |
| --- | --- | --- |
| Deterministic Copilot routing | 24/26 expected routes | Editorial reference set |
| Hosted Copilot routing | 3/3 expected routes in the final smoke run | Two knowledge turns and one soil turn |
| Hosted crop vision | 3.06–5.68 s across three completed image requests | Small licensed-image smoke set |
| Planetary Computer raster reads | 17.14 s cold and 313 ms warm | One documented Sentinel-2 benchmark box |
| AGMARKNET | Local unavailable-data workflow verified | Authenticated prices and live latency pending |

The retrieval scores measure reference agreement. The vision smoke runs establish integration behavior. Diagnostic classification accuracy, calibrated confidence, field outcomes, and production throughput remain unmeasured. See [results and evaluation methods](EVALUATION.md).

## Technology stack and repository layout

| Layer | Technology |
| --- | --- |
| Dashboard | React, TypeScript, Vite, Leaflet, Recharts, jsPDF |
| API and persistence | Python 3.11, FastAPI, Pydantic, HTTPX, SQLite |
| Retrieval | SQLite FTS5, optional Sentence Transformers and FAISS |
| Imagery | Pillow, NumPy, Rasterio, Shapely, PyProj |
| Verification | pytest, Vitest, Testing Library, Playwright and Edge |

```text
ecoreason_api/       FastAPI app, services, providers and repositories
src/                 React dashboard and API client
knowledge/           Curated sources, regional registry and evaluation queries
scripts/             Evaluations, benchmarks and browser checks
tests/               Backend regression tests
docs/                Screenshots and demonstration materials
app.py               Legacy Streamlit entry point
```

## Run locally

Prerequisites are Python 3.11 and Node.js 22 or a compatible newer version. These commands use PowerShell from the repository root.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-api.txt
npm ci
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Install optional geospatial dependencies for raster processing and the test suite for local verification.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-geo.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
```

Run the backend and frontend in separate terminals.

```powershell
.\.venv\Scripts\python.exe -m uvicorn ecoreason_api.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

```powershell
npm run dev -- --host 127.0.0.1
```

Open the dashboard at `http://127.0.0.1:5173` and FastAPI's interactive reference at `http://127.0.0.1:8000/docs`.

### Environment configuration

FastAPI reads the root `.env`. Process variables take precedence. The tracked [template](.env.example) documents safe defaults and controls for timeouts, concurrency, CORS, and provider limits. Put provider keys in the server environment and keep `VITE_API_BASE_URL` public.

| Capability | Variables |
| --- | --- |
| Local storage | `ECOREASON_DATABASE_PATH`, optional `ECOREASON_KNOWLEDGE_DATABASE_PATH` |
| Groq vision | `ECOREASON_VISION_PROVIDER=groq`, `ECOREASON_VISION_MODEL`, `ECOREASON_VISION_API_KEY` |
| Groq Copilot routing | `ECOREASON_COPILOT_PROVIDER=groq`, `ECOREASON_COPILOT_MODEL`, `ECOREASON_COPILOT_API_KEY` |
| Market feed | `ECOREASON_DATA_GOV_API_KEY` |
| Weather and imagery | `ECOREASON_OPEN_METEO_ENABLED`, `ECOREASON_NASA_POWER_ENABLED`, `ECOREASON_GEO_PROVIDER` |
| Optional hybrid retrieval | `ECOREASON_KNOWLEDGE_MODEL_PATH`, `ECOREASON_KNOWLEDGE_MODEL_REVISION`, `ECOREASON_KNOWLEDGE_HYBRID_ENABLED` |

For hybrid search, install `requirements-knowledge.txt`, provision the local multilingual MiniLM model, set its path and revision, and run `python build_index.py --hybrid`. Then set `ECOREASON_KNOWLEDGE_HYBRID_ENABLED=true` and restart.

## API reference

| Method and route | Purpose |
| --- | --- |
| `GET /health`, `GET /ready` | Service and storage probes |
| `GET /api/v1/farms`, `POST /api/v1/farms` | Read or create local farm profiles |
| `GET /api/v1/crops/coverage`, `POST /api/v1/crops/recommend` | District coverage and crop screening |
| `POST /api/v1/soil/assess`, `POST /api/v1/climate/assess` | Soil and climate screening |
| `POST /api/v1/market/prices`, `POST /api/v1/market/profitability` | Reported prices and scenario economics |
| `GET /api/v1/disease/capabilities`, `POST /api/v1/disease/analyze` | Vision configuration and multipart screening |
| `POST /api/v1/geospatial/scenes/search`, `POST /api/v1/geospatial/indices/from-scene` | Sentinel-2 search and index calculation |
| `POST /api/v1/twin/snapshot`, `POST /api/v1/twin/simulate` | Farm state and what-if analysis |
| `POST /api/v1/optimization/crops`, `POST /api/v1/sustainability/assess` | Ranking and EcoScore |
| `POST /api/v1/copilot/chat`, `POST /api/v1/knowledge/search` | Bilingual Copilot and source retrieval |

The running OpenAPI description includes request schemas, validation rules, and additional endpoints.

## Sources and acknowledgements

The regional registry uses ICAR and ICAR-CRIDA district material, Tamil Nadu Agricultural University, Punjab Agricultural University, KVK Samrala, and the National Horticulture Board. Weather and remote sensing use Open-Meteo, NASA POWER, Sentinel-2, and Microsoft Planetary Computer. Market records come through Data.gov.in when authenticated access is available. See [source links, coverage and attribution](DATA_SOURCES.md), including the public crop-image licenses.

## Limitations and future scope

- The deployment is local-first. Public deployment requires authentication, farm ownership isolation, and production operations validation.
- Most new district entries supply sourced calendars. Broader numeric suitability, regional soil bands and up-to-date planting guidance require additional validation.
- Hosted screeners and tool routing depend on model availability, consent and provider quotas. Agronomic diagnoses and interventions require local professional validation.
- Authenticated AGMARKNET coverage and latency remain pending. Historical prices retain their reporting dates.
- Future work includes independent field evaluation, region-by-region source refreshes, calibrated abstention, and authenticated shared deployment.

## Demonstration

The 4:30 walkthrough was recorded in Microsoft Edge at 1080p. The local export is `artifacts/EcoReason_AI_Demo.mp4`. Video distribution is handled through [GitHub Releases](https://github.com/shitizkumar/EcoReason-AI/releases).

The [demonstration script](docs/DEMO_SCRIPT.md) and [storyboard](docs/DEMO_STORYBOARD.md) document the recorded workflows and evidence boundaries.
