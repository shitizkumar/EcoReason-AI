# EcoReason AI architecture

## Milestone 8

```mermaid
flowchart LR
    Client[HTTP client] --> API[FastAPI and Pydantic contracts]
    API --> Rules[Environmental risk rules]
    API --> Interventions[Curated interventions]
    API --> Farms[Farm repository]
    Farms --> SQLite[Local SQLite database]
    API --> Agronomy[Crop and soil screening]
    Agronomy --> Catalog[Versioned source profiles and thresholds]
    API --> Risk[Climate screening]
    API --> Market[Market analysis and scenarios]
    Risk --> Weather[Weather adapters]
    Market --> Mandi[Data.gov.in adapter]
    Weather --> HTTP[Shared async client]
    Mandi --> HTTP
    API --> ImageUpload[Bounded multipart ingress]
    ImageUpload --> Preprocess[CPU image validation and normalization]
    Preprocess --> Disease[Disease screening and context]
    Disease --> Vision[Optional classifier adapter]
    Vision --> HTTP
    Disease --> Evidence[Curated disease evidence]
    API --> Geometry[Boundary validation and metrics]
    Geometry --> Farms
    API --> Geo[Sentinel-2 discovery and raster analysis]
    Geo --> HTTP
    Geo --> Raster[Window alignment and NumPy indices]
    API --> Twin[Farm snapshots and scenario engine]
    Twin --> Farms
    Twin --> Ranking[Deterministic optimization and EcoScore]
    Streamlit[Legacy Streamlit UI] --> Memory[Session memory]
    Memory --> Rules
    Streamlit --> Interventions
    Streamlit --> Retrieval[FAISS and optional hosted retrieval]
```

The FastAPI application validates measurements and delegates to the existing Python functions. The versioned assessment route is stateless and returns the rule identifiers, input metrics, rationale and associated interventions. It accepts partial measurements and discloses how missing inputs affect detection. The assessment calculation requires no credentials or model startup.

The application initializes SQLite at startup. Farm endpoints use a repository interface with a SQLite implementation that opens one connection per operation. Writes use transactions and parameterized SQL. Farm profiles are stored as validated JSON with indexed identifiers and stable insertion order. The API caps page size at 100 and uses offsets, which suit small local collections. SQLite handlers run in the worker thread pool. Liveness checks the process. Readiness checks that the farm table can be queried.

Provider adapters use the existing async fetch interface. The app lifespan owns a shared HTTPX connection pool. Per-provider deadlines include queueing and retries, and bounded TTL caches hold validated results. Transient statuses and network failures get bounded retries with exponential backoff or upstream `Retry-After` within the deadline. The client uses fixed TLS endpoints, disables redirects and automatically discovered proxies, rejects oversized responses, and avoids exposing provider errors or credentials in API responses. The market key is added in the transport layer after request dispatch, so HTTPX's client-level URL log omits it. Each worker maintains independent caches and concurrency limits. Concurrent cache misses for the same key can still issue separate requests.

The crop module filters the pilot catalog by district, season and confirmed irrigation where the sowing window requires it. Temperature and pH are scored on a plateau with linear taper to their tolerance limits. A mapped preferred texture scores 100. Rainfall coverage is growing-period rainfall divided by the minimum reference water depth, capped at 100%. At least two components are needed for a score. A temperature or pH beyond the tolerance boundary caps it at zero. The volume estimate multiplies water depth in millimetres by area in hectares and 10. It estimates crop water need over the growing period. The separate soil screening informs input planning without changing crop rank.

The soil module classifies the readings that match its coverage, units and methods. The default composite averages at least four available scores among pH, organic carbon, N, P, K and electrical conductivity. Low or out-of-range readings contribute 40 points. High nutrient readings contribute 75 points to flag further review. Medium readings, high organic carbon and in-range pH or conductivity contribute 100 points. Moisture is reported with its measurement basis. Callers embedding the app can pass a `SoilThresholds` configuration to `create_app`. These are screening conventions and have no field validation.

Climate screening uses seven local days from each Open-Meteo partition. Heat and cold compare daily extrema to configured thresholds that narrow to the documented species optimum for maize and groundnut. Heavy rain uses peak daily precipitation. The low-rainfall flag requires seven consecutive daily totals. User observations are analyzed in their own window. NASA POWER history uses UTC dates, reports sample coverage, and withholds aggregate rainfall if any day is missing. Neither series is a field-level validation dataset.

The market adapter validates price order and exact filter matches and reports rejected records. Historical analysis uses dated rows on the returned page or a supplied historical series. Trends group records by district, mandi, variety and grade, with daily medians and endpoint changes. Profitability uses decimal arithmetic. Revenue is normalized price times expected output, ROI is profit divided by cost, break-even price is cost divided by expected output, and break-even yield is cost divided by price. Zero denominators return null. Sensitivity varies only price and comparisons rank profit per hectare.

Species descriptors and regional sowing guides are now separate. Adding a state or district requires verified local calendar, irrigation and cropping-practice evidence in the registry. The Coimbatore pilot retains its existing behavior.

The disease ingress caps the full multipart body before parsing, including requests without a Content-Length, and bounds both upload duration and in-flight screenings. Starlette may spool larger image parts temporarily. Files close as soon as the form is read, and client filenames are ignored. Pillow verifies content, MIME, dimensions and frame count, checks for decompression bombs, corrects EXIF orientation and re-encodes an aspect-preserving, metadata-free JPEG. CPU image work runs in a worker thread. Exposure and edge-detail checks are screening heuristics.

The vision classifier protocol accepts a prepared image and typed crop context and returns a closed vocabulary of findings. The Groq adapter uses the existing HTTP pool with a separate inference deadline, a per-worker request budget, and bounded retries for explicit HTTP 429 responses. The app keeps uploads and vision results out of its cache and database. Only the sanitized image, declared crop and growth stage go to the provider after consent. The model gets no tools. Strict output validation rejects free text, unknown identifiers and out-of-schema actions. The service matches candidate codes to curated evidence for the declared or inferred crop, suppresses candidates when crop labels conflict, and provides application-authored guidance.

The disease knowledge interface currently resolves curated references. A future RAG adapter can add passage-level evidence after relevance and source checks. Farm, soil and supplied weather context are interpreted locally and can inform which stresses to investigate. A future MobileNet or EfficientNet adapter can use the same classifier interface, with model initialization and inference off the API event loop. No local classifier weights are included.

### Geospatial processing

GeoJSON accepts closed two-dimensional Polygon and MultiPolygon rings with up to 2,048 combined positions. Shapely validates topology, PyProj calculates WGS84 ellipsoidal area and the centroid uses a local UTM projection. The service preserves original ring coordinates and stores optional boundaries in existing SQLite profile JSON. A reported farm area remains independent of its geodesic boundary area.

After explicit consent, scene search sends only the area’s bounding box, dates and filter parameters in a POST body to a fixed public STAC endpoint. Planetary Computer is primary, and Copernicus Data Space can serve as the metadata fallback. Uncached searches have a per-process request budget. The live analysis validates the chosen scene’s identity, approved Sentinel Azure Blob asset hosts and paths, then obtains a short-lived SAS. SAS values are attached below HTTPX URL logging and never enter the API response. Only HTTP 206 reads with verified byte ranges are accepted. GDAL reads via a read-only opener and receives neither a network URL nor a user filename. The service disables sidecar discovery and PROJ network access. It caches bounded public ranges and metadata in memory, and does not persist farm imagery. The per-analysis remote asset transfer budget is 16 MiB, each range chunk is 128 KiB, and the default processing deadline is 60 seconds. Limits are process-local, so deployments with multiple workers need a shared quota policy.

Rasterio uses one-band GeoTIFFs and accepts finite, north-up affine grids in WGS84 geographic or WGS84 UTM CRS. It reads windows against the farm polygon and aligns bands to the clipped NIR grid using nearest neighbor, with pixel centers defining the farm mask. It rejects partial NIR coverage, caps decoded input, working windows and decompression blocks, and preserves NoData through resampling. Optional SCL retains classes 4, 5 and 6. Without SCL, cloud and shadow quality remain unknown. BOA values outside 0–1, nonfinite pixels and small denominators are masked. Published area, size and pixel budgets apply before raster processing. CPU work runs off the event loop. The processing deadline is checked between native operations, and HTTP range reads have their own deadline. Native decoding is cooperative, so a single native call may finish after the configured deadline. The transport and calculation functions can be dispatched through a future background worker without changing the API’s index contracts.

NumPy calculates NDVI as `(NIR - RED) / (NIR + RED)`, NDMI as `(NIR - SWIR) / (NIR + SWIR)`, and EVI as `2.5 * (NIR - RED) / (NIR + 6 * RED - 7.5 * BLUE + 1)`. Outputs include per-index coverage, distribution statistics, packed masks, and optional PNG overlays with a native CRS and affine transform. Only the overlay color ramp is clipped for display. Temporal change uses the intersection of valid pixels on matching grids, requires two SCL masks and matching radiometry, and withholds change below the common-coverage threshold. Soil, crop, supplied weather and environmental screening can provide context without inferring a cause.

The Streamlit entry point still handles the environmental conversation and optional scientific retrieval. Its deterministic assessment can finish if retrieval fails. Scientific retrieval requires the legacy dependencies, a usable embedding model and index, and hosted provider access. Its availability and output quality need independent verification.

### Knowledge and copilot

The local knowledge index chunks approved-source documents by language and normalizes each chunk to a content hash. SQLite stores metadata, an FTS5 index, and optional embedding rows and serialized FAISS indexes. Incremental ingestion retains unchanged embeddings, removes stale chunks, and invalidates outdated dense indexes. Keyword relevance and optional cosine relevance are filtered before reciprocal-rank fusion and document deduplication. The small adjacency graph adds a bounded ranking signal and returns only relationships with retrieved supporting citations. The same database can serve multiple local readers. An operator rebuild and application restart refresh semantic model state.

A fixed supervisor routes explicit requests and bilingual phrases, with optional consented Groq classification when the deterministic router cannot choose a tool. It dispatches through a fixed in-process ASGI route map, reusing the underlying validation and business logic. The supervisor has per-turn tool and time limits, admits a bounded number of simultaneous requests, and returns separate tool results and validated citations. Knowledge excerpts are data and never enter hosted routing prompts. The hosted output is a typed tool identifier. The synthesis layer derives localized messages and counts from validated tool outputs.

Sessions are expiring, process-local bearer tokens. They retain only turn count, the previous tool selection, and language. The copilot triggers no snapshot writes, and external tools require explicit consent. Worker threads may finish a local computation after the supervisor has reached its deadline. Shared sessions, public authentication, and production quota enforcement remain deployment gates.

### Farm twin and optimization

Snapshot capture writes immutable dated farm and assessment records in SQLite. The table is indexed by farm and insertion order for paginated reads. Each snapshot records source context, measurement dates and freshness, missing sections, stored profile data, and derived soil, weather, regional and environmental screens. The completeness ratio counts present sections. Historical records preserve the capture-time assessment. Forecasts, market prices, disease and vegetation entries are caller-attributed. The persisted schema contains no uploaded image bytes. Snapshot history and farm data are local-only until the ownership and access-control gates close.

Simulation reads a farm and applies scenario overrides without mutating it. Market arithmetic normalizes area, output and cost and uses decimal prices and costs. An unknown price withholds price-dependent metrics while retaining production, cost and break-even price where defined. Scenario output compares net profit with the selected baseline and includes price downside, available water, and screening of assumed soil and climate. Weather, soil and water assumptions never change expected yield automatically. The engine reuses provincial eligibility checks and global species descriptors with their distinct scopes.

Optimization filters scenario constraints first. It min-max normalizes profitability and water productivity across eligible alternatives and combines them with the policy's 0–100 soil, climate and sustainability scales. Positive-weight objectives must be available. Pareto dominance and weight sensitivity are deterministic and use the active objectives. EcoScore excludes missing indicators from its weighted mean, withholds the mean below the configurable completeness threshold, includes the supplied provenance, and compares only consistent active components and benchmarks in optimization.

Twin write endpoints cap JSON bodies at 1 MiB by default and process at most 100 scenarios. A per-process admission limit covers parse and execution, and calculations run off the event loop. The service emits operation, outcome and duration without recording farm details. The public deployment, multi-worker quotas and dependency work remain in the hardening phase.

## Milestone 9: React dashboard and reports

The Vite client is a local-only presentation layer over the existing `/api/v1` contracts. Its single typed fetch client centralizes API origin configuration, timeout and cancellation behavior, JSON and multipart handling, and safe error extraction. A hash-based navigation shell keeps the dependency set small; the workspace and map are lazy-loaded, while chart and PDF modules load only when results or reports require them. UI text is rendered as React text and JSON; provider output is never inserted as HTML.

Farm creation, regional crop and soil screening, climate assessment, disease screening, market lookup and economics, boundary validation, catalog scene discovery and analysis, twin simulation, optimization, EcoScore, copilot, report export and health probes call the established service contracts. The dashboard does not synthesize missing values. A user must opt into coordinate lookup because the current climate API does not include request-level consent or offline observation-only handling. Copilot options map to its existing consent contract. Satellite calls send a farm ID or drawn GeoJSON boundary only after catalog consent.

The map uses Leaflet with OpenStreetMap attribution and its public tile service. Farm polygons are drawn from map clicks, then validated by the backend. Catalog scene discovery is user-triggered, bounded to one query at a time, and immediately analyzes the first returned scene; later scenes can be compared through the existing chronological comparison endpoint. Returned backend PNG overlays are displayed as calculated images with CRS and extent metadata and are available in the report. No client-generated vegetation map is presented as an observation. OpenStreetMap tiles and satellite data remain subject to their respective terms and usage limits.

Reports are generated in the browser from the successful typed API responses held in React state for that session. They include available sections, timestamps, source URLs, limitations, and backend-provided raster overlays. They do not query providers or infer omitted values. A standard jsPDF font currently limits Hindi glyph rendering. Farm and report data are not persisted by the frontend, but the backend stores farm profiles and snapshots in SQLite.

FastAPI CORS accepts only the comma-separated `ECOREASON_CORS_ORIGINS` list; credentials are disabled. Vite and documented Uvicorn commands bind to loopback. Authentication, authorization, CSRF policy for authenticated sessions, and farm ownership isolation remain incomplete, so this system is for local development and must not be exposed publicly.

## Extension points

Keep transport contracts and agronomic calculations separate. Carry measurement units, timestamps and provenance through domain outputs before integrating them in the digital twin, copilot and PDF reports. The [implementation plan](IMPLEMENTATION_PLAN.md) lists the sequence and acceptance gates.

The farm API is suitable for loopback development. It stores farm records in a local SQLite file, and any client that can reach the API can list and read them. Authentication, authorization, body-size and rate limits, and production operations controls remain open.
