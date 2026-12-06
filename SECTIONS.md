# AgriNexus AI — Developer Onboarding & Codebase Study Guide

> **Scope note:** This guide covers **only the AgriNexus AI repository** (`AgriNexus-main-2`). The separate `ChatGPT-Antigravity-Bridge` project is unrelated and intentionally excluded.
>
> **Non-runtime / reference folders you can ignore while studying core code:**
> - `sample proj/` (`OpenFarm-main`, `geokml-oss-master`): reference open-source repos from which some real-data helpers (`apps/backend/app/services/realdata/`) were adapted.
> - `agents/`: external MCP agent team configs (`team.json`, `configs/*.mcp.json`) not used by the runtime web app or API.
> - `datasets/`, `leaf_dataset/`, `sample images/`: raw training/evaluation datasets and sample leaf photos.
> - `agrinexus_*.zip`, `*.pptx`, `UAT_FLAW_REPORT.md`, `INTEGRATION_REPORT.md`, `plan.md`, `docs/`: archives, presentations, and historical reports.

---

## Section 1: Backend API & Core Services (FastAPI Gateway)

### 1. Purpose
This section is the HTTP backbone of AgriNexus AI. It boots the FastAPI application, configures CORS, wires up all 17 `/api/v1/*` domain routers, and hosts the non-ML business logic services (farms, expenses, crop calendars, mandi listings, commodity prices, government schemes, shopping lists, and activity logging). Every frontend request enters the backend here before fanning out to the database, ML services, or external APIs.

### 2. Files and Folders
- `apps/backend/app/main.py` — FastAPI app factory, CORS middleware, router registration, `/health`
- `apps/backend/app/core/config.py` — Pydantic `Settings` class
- `apps/backend/app/core/crop_types.py` — Canonical crop type definitions
- `apps/backend/app/api/` — Domain routers:
  - `activity.py`, `admin.py`, `calendar.py`, `expenses.py`, `farms.py`, `mandi.py`, `prices.py`, `schemes.py`, `shopping.py`
  - *(Auth, Disease, Soil, Crops, Satellite, Weather, and Advisor routers live here too and are covered in detail in Sections 3, 7, 9, and 10)*
- `apps/backend/app/services/` — Core domain services:
  - `activity_logger.py`, `calendar_gen.py`, `crop_seasons.py`, `expense_optimizer.py`, `prices.py`, `schemes.py`, `shopping.py`, `knowledge_base.json`
- `apps/backend/tests/` — Backend pytest suite (`conftest.py`, `test_farm_ownership.py`, `test_crop_types.py`, etc.)
- `start-services.js`, `package.json`, `docker-compose.yml`, `apps/backend/Dockerfile` — Local and Docker startup wiring

### 3. Entry Point & First Trace
- **Entry point:** `apps/backend/app/main.py` (`app = FastAPI(...)`), launched via `npm run backend:dev` or `uvicorn app.main:app --app-dir apps/backend --port 8000 --reload`.
- **Trace first:** `POST /api/v1/farms/` in `apps/backend/app/api/farms.py` → follows Pydantic validation, JWT user injection (`deps.get_current_active_user`), optional boundary/GPS parsing, SQLAlchemy insert into `farms`, and activity logging.

### 4. Inputs, Outputs & Connections
- **Inputs:** JSON or `multipart/form-data` HTTP requests from the Next.js frontend (or Swagger UI at `/docs`).
- **Outputs:** JSON responses serialized by Pydantic schemas and HTTP status codes.
- **Connects to:** **Section 2** (DB session via `get_db`), **Section 3** (JWT dependencies via `deps.py`), **Section 4** (consumed by `apps/web/lib/api.ts`), and delegates specialized endpoints to **Sections 7, 9, and 10**.

### 5. Env Vars, Config & External Services
- `apps/backend/app/core/config.py` loads `apps/backend/.env` (`PROJECT_NAME`, `API_V1_STR`, `DATABASE_URL`, `SECRET_KEY`, `BACKEND_CORS_ORIGINS`, ML thresholds, `SENTINEL1_STAC_URL`).
- No external services required just to boot core CRUD endpoints.

### 6. Three Questions You Should Be Able to Answer
1. How does `apps/backend/app/main.py` make the root `ml/` package importable from inside `apps/backend/`?
2. Which routers enforce strict per-user ownership checks (e.g., `Farm.user_id == current_user.id`) versus returning global/static data?
3. How do `start-services.js` and `docker-compose.yml` differ in how they run the backend and mount code/models?

### 7. Known Weak Spots
- `BACKEND_CORS_ORIGINS` is defined in `config.py` but **ignored** in `main.py`, which instead hardcodes a regex allowing `localhost` and RFC1918 LAN IPs (no production domain support without code changes).
- `config.py` still uses deprecated Pydantic v1 `@validator` and `class Config` syntax on Pydantic `2.13.5`.
- `apps/backend/Dockerfile` runs `uvicorn ... --reload` (a dev flag) in the container CMD.
- Several domain services (`prices.py`, `schemes.py`, `shopping.py`, `expense_optimizer.py`) rely heavily on static/curated local data rather than live market feeds (**UNSURE** whether `prices.py` calls any external mandi API without reading it in full).
- `apps/backend/ml/` is an empty leftover directory next to root `ml/`.

---

## Section 2: Database, Models & Schema Bootstrapping

### 1. Purpose
This section defines all relational tables in SQLAlchemy and manages database connectivity across PostgreSQL (Docker/production) and SQLite (local development). Rather than using versioned Alembic migrations, the app bootstraps tables at import time and seeds a local demo account with sample farm/satellite data.

### 2. Files and Folders
- `apps/backend/app/db/database.py` — `engine`, `SessionLocal`, `Base`, `get_db()`, PostgreSQL-to-SQLite fallback
- `apps/backend/app/models/` — All SQLAlchemy ORM models:
  - `user.py` (`User`, `UserRole`)
  - `farm.py` (`Farm`, `SoilReport`)
  - `satellite.py` (`SatelliteObservation`, `EarthIntelligenceForecast`)
  - `vegetation.py` (`VegetationIndexObservation`, `WeatherIndexSnapshot`, `SoilEstimateCache`)
  - `scan.py` (`ScanLog`)
  - `chat.py` (`ChatMessage`, `ChatMessageFeedback`)
  - `calendar.py` (`CropCalendar`, `CalendarEvent`)
  - `expense.py` (`Expense`)
  - `mandi.py` (`MandiListing`)
  - `shopping.py` (`ShoppingList`, `ShoppingListItem`)
  - `activity.py` (`ActivityLog`)
- `apps/backend/app/schemas/` — Shared Pydantic request/response schemas (`user.py`, `soil.py`, `crops.py`; other routers define schemas inline)
- `apps/backend/seed_demo_farm.py` (and root `seed_demo_farm.py`) — Idempotent demo user, farm, and SAR seeding
- `apps/backend/app/main.py` (lines 46–76) — Startup `create_all`, ad-hoc column migration, and demo seed invocation

### 3. Entry Point & First Trace
- **Entry point:** `apps/backend/app/db/database.py` (engine creation) and `apps/backend/app/main.py` lines 46–76 (bootstrapping).
- **Trace first:** Start the backend cleanly (or run `pytest apps/backend/tests/test_farm_ownership.py`) and trace how `database.py` picks the DB URL → `main.py` imports all model classes so they register on `Base.metadata` → `Base.metadata.create_all(bind=engine)` creates tables → `seed_demo_farm.seed_data_for_db()` populates the demo user.

### 4. Inputs, Outputs & Connections
- **Inputs:** SQLAlchemy queries/inserts via `db: Session = Depends(get_db)` from API routers and services.
- **Outputs:** ORM model instances persisted to PostgreSQL or SQLite; cached external observations (`vegetation_index_observations`, `weather_index_snapshots`, `soil_estimate_cache`).
- **Connects to:** **Section 1** (all CRUD routers), **Section 3** (`User`), **Section 7** (`Farm`, `SatelliteObservation`, `VegetationIndexObservation`), **Section 9** (`ScanLog`, `SoilReport`), **Section 10** (`ChatMessage`, `WeatherIndexSnapshot`, `SoilEstimateCache`).

### 5. Env Vars, Config & External Services
- `DATABASE_URL` (defaults to `postgresql://agrinexus_user:agrinexus_password@localhost:5432/agrinexus_db` in `config.py`; falls back to `sqlite:///./agrinexus_dev.db` only if `psycopg2` cannot be imported).
- PostgreSQL 15 container (`db` service in `docker-compose.yml`) or local SQLite file.

### 6. Three Questions You Should Be Able to Answer
1. Under what exact condition does `database.py` fall back from PostgreSQL to SQLite—and what happens if `psycopg2` *is* installed but Postgres isn't running?
2. Why does `main.py` explicitly import every model file even when `main.py` doesn't reference them directly?
3. Which tables store farmer-entered domain data versus cached third-party remote-sensing/weather/soil API results?

### 7. Known Weak Spots
- **No real Alembic migrations:** `alembic==1.13.1` is listed in `requirements.txt`, but there is no `alembic.ini` or `alembic/` directory. Schema evolution relies on `Base.metadata.create_all` plus a manual `ALTER TABLE ... ADD COLUMN crop_type_id` snippet in `main.py`. Adding/renaming columns in production Postgres will fail or silently drift.
- **Multiple stale `.db` files** exist in both the repo root (`agrinexus.db`, `agrinexus_dev.db`) and `apps/backend/` (`agrinexus.db`, `agrinexus_dev.db`, `app.db`) because SQLite relative URLs (`sqlite:///./...`) depend on current working directory.
- **Duplicate seed scripts** exist at both `./seed_demo_farm.py` and `./apps/backend/seed_demo_farm.py` (**UNSURE** whether they are identical or have drifted).
- `Base = declarative_base()` is imported from deprecated `sqlalchemy.ext.declarative` (SQLAlchemy 2.0 recommends `sqlalchemy.orm.DeclarativeBase`).
- Schema bootstrapping runs at **module import time** inside `main.py` instead of a FastAPI `lifespan` handler, which can cause side effects during test imports.

---

## Section 3: Authentication, Authorization & Session Security

### 1. Purpose
This section handles user registration, password hashing, JWT issuance/verification, and role checks (`farmer`, `expert`, `admin`) across both the FastAPI backend and the Next.js frontend. It gates protected endpoints via FastAPI dependencies and guards client-side routes via a global React provider backed by a Zustand store.

### 2. Files and Folders
- **Backend:**
  - `apps/backend/app/core/security.py` — `bcrypt` password hashing/verification, HS256 JWT creation
  - `apps/backend/app/api/deps.py` — `get_current_user`, `get_current_active_user`, `get_current_user_optional`, `get_current_active_admin`, `get_current_active_superuser`
  - `apps/backend/app/api/auth.py` — `/api/v1/auth/register`, `/login`, `/me` (`GET`/`PUT`)
  - `apps/backend/app/api/admin.py` — `/api/v1/admin/login` and admin-gated endpoints
  - `apps/backend/app/models/user.py`, `apps/backend/app/schemas/user.py`
- **Frontend:**
  - `apps/web/store/authStore.ts` — Zustand auth state (`login`, `adminLogin`, `register`, `logout`, `checkAuth`)
  - `apps/web/components/AuthProvider.tsx` — Client route protection & loading/diagnostic screen
  - `apps/web/components/auth/AuthModal.tsx`
  - `apps/web/app/login/page.tsx`, `apps/web/app/register/page.tsx`, `apps/web/app/admin/login/page.tsx`

### 3. Entry Point & First Trace
- **Entry point:** `apps/web/store/authStore.ts` (`login()`) → `POST /api/v1/auth/login` in `apps/backend/app/api/auth.py`.
- **Trace first:** Submit `/login` → `authStore.login` posts `x-www-form-urlencoded` to `/api/v1/auth/login` → `security.verify_password` + `create_access_token` → token saved in `localStorage("agrinexus_token")` → Axios request interceptor attaches `Authorization: Bearer <token>` → `GET /api/v1/auth/me` validates JWT in `deps.get_current_user`.

### 4. Inputs, Outputs & Connections
- **Inputs:** Email/phone/username + password; `Authorization: Bearer <jwt>` headers.
- **Outputs:** Signed HS256 JWT (`sub = user.id`, 7-day expiry) and `UserResponse` JSON.
- **Connects to:** **Section 2** (`User` table), **Section 1** (every protected router depends on `deps.py`), **Section 4** (`apps/web/lib/api.ts` injects the token and wraps the app in `AuthProvider`).

### 5. Env Vars, Config & External Services
- `SECRET_KEY` (HS256 signing key; defaults to hardcoded `"supersecretjwtkeyforagrinexusdevonly123!"` in `config.py` and `docker-compose.yml`).
- `ACCESS_TOKEN_EXPIRE_MINUTES` (default `10080` = 7 days).
- No external identity provider (self-contained JWT + bcrypt).

### 6. Three Questions You Should Be Able to Answer
1. What is the difference between `deps.get_current_active_user` and `deps.get_current_active_user_optional`, and which endpoints use the optional one?
2. How does the Axios client (`apps/web/lib/api.ts`) attach the JWT on every request and what happens when the backend rejects a token?
3. How do `/api/v1/auth/login` and `/api/v1/admin/login` differ in payload format and role enforcement?

### 7. Known Weak Spots (Critical — Fix Before Any Public Deployment)
- **Self-privilege escalation:** `register_user` (`auth.py:37`) accepts `user_in.role` directly, AND `PUT /api/v1/auth/me` (`auth.py:130–131`) lets any authenticated user overwrite `current_user.role = user_in.role` (e.g., upgrading themselves to `"admin"`).
- **Hardcoded demo password backdoor:** `auth.py:75–77` accepts `"password123"`, `"admin123"`, or `"Password123!"` for any admin or user ID `1`/`2` even if the stored password hash does not match.
- **Admin fallback on unauthenticated optional endpoints:** `deps.get_current_user_optional` (`deps.py:56–60`) falls back to returning the **first admin user** in the DB when no token is provided.
- **403 vs 401 mismatch:** `deps.get_current_user` raises HTTP `403 Forbidden` on an invalid/expired JWT, whereas the frontend Axios interceptor (`api.ts:51`) only clears `localStorage` on HTTP `401`.
- **Frontend route-guard mismatches:** `AuthProvider.tsx` checks `pathname.startsWith("/dashboard/admin")` even though the admin page lives at `/admin`, and `PUBLIC_ROUTES` omits `/admin/login`, `/terms`, and `/api-policy` (which can trigger unwanted redirects to `/login` when unauthenticated).
- **JWT storage & lifecycle:** Tokens live in `localStorage` (XSS-exposed), last 7 days, have no refresh/revocation mechanism, and `security.py` uses deprecated `datetime.utcnow()`.

---

## Section 4: Frontend Structure, Routing & Data Layer

### 1. Purpose
This section is the Next.js 16 + React 19 application shell that hosts all AgriNexus UI modules, manages API clients, global stores, styling tokens, and navigation. Notably, AgriNexus uses a hybrid navigation pattern: the root route (`/`) acts as an all-in-one SPA shell switching between 15 modules in state, while individual `/dashboard/*` routes also exist as standalone wrappers.

### 2. Files and Folders
- `apps/web/package.json`, `apps/web/next.config.js`, `apps/web/tailwind.config.ts`, `apps/web/tsconfig.json`, `apps/web/eslint.config.mjs`
- `apps/web/app/layout.tsx` — Root HTML shell wrapping `<AuthProvider>` and `<Toast />`
- `apps/web/app/globals.css` — Tailwind base styles and custom theme CSS
- `apps/web/app/page.tsx` — Main unified workspace shell (`NAV_ITEMS` switching 15 modules via state/searchParams)
- `apps/web/app/dashboard/page.tsx` — Redirects `/dashboard` back to `/`
- `apps/web/lib/api.ts` — Two Axios instances: `api` (15s timeout) and `diseaseApi` (120s timeout for cold ConvNeXt load), with LAN-IP auto-detection and JWT interceptors
- `apps/web/lib/cropTypes.ts` — Frontend crop taxonomy metadata
- `apps/web/store/authStore.ts`, `apps/web/store/toastStore.ts` — Global Zustand stores
- `apps/web/components/Toast.tsx`, `apps/web/components/common/CropTypeSelector.tsx`

### 3. Entry Point & First Trace
- **Entry point:** `apps/web/app/layout.tsx` → `apps/web/components/AuthProvider.tsx` → `apps/web/app/page.tsx`.
- **Trace first:** Load `http://localhost:3000/` in the browser and trace `RootLayout` → `AuthProvider` calling `useAuthStore.checkAuth()` → `Home` rendering `NAV_ITEMS` and switching `activeModule` (e.g., `/?module=satellite` or sidebar click).

### 4. Inputs, Outputs & Connections
- **Inputs:** User navigation/interactions, URL query params, `localStorage` auth token, backend JSON responses.
- **Outputs:** Rendered React UI and HTTP requests dispatched via `api` / `diseaseApi`.
- **Connects to:** **Section 1** (HTTP calls to FastAPI), **Section 3** (`AuthProvider` + `authStore`), **Section 5** (renders the 15 feature modules), **Section 6** (hosts the map inside `SatelliteModule` / farm views).

### 5. Env Vars, Config & External Services
- `NEXT_PUBLIC_API_URL` (defaults to `http://localhost:8000` in `apps/web/lib/api.ts`).
- Runs on port `3000` (`npm run web:dev` or `web` container in `docker-compose.yml`).

### 6. Three Questions You Should Be Able to Answer
1. Why does `apps/web/lib/api.ts` export two separate Axios clients (`api` and `diseaseApi`)?
2. What does the request interceptor in `api.ts` do when you open the app from a phone on the same LAN (`192.168.x.x`) instead of `localhost`?
3. Why does navigating to `/dashboard` redirect to `/`, and how do the `/dashboard/<feature>/page.tsx` routes relate to the sidebar in `apps/web/app/page.tsx`?

### 7. Known Weak Spots
- **Split routing architecture:** Almost all features are reachable both via state-switching inside `/` (`app/page.tsx`) AND via individual `/dashboard/<feature>/page.tsx` routes—creating duplicated layout/navigation expectations and making deep links inconsistent.
- **No Server Components / RSC boundary:** Root `AuthProvider` and `app/page.tsx` are `"use client"`, so the app effectively runs as a client-side SPA inside Next.js without leveraging Server Components or Next.js route caching.
- **React Query under-utilized (UNSURE of exact coverage):** `@tanstack/react-query` is installed in `apps/web/package.json`, but there is no `QueryClientProvider` visible in `apps/web/app/layout.tsx`—meaning modules likely use manual `useEffect` + `axios` calls instead of React Query caching.
- **Hardcoded `:8000` override in `api.ts:28–30`:** Any non-localhost, non-`vercel.app` hostname is forcefully rewritten to `http://${hostname}:8000`, which would break HTTPS or reverse-proxied production domains.

---

## Section 5: Dashboard UI Pages & Feature Modules

### 1. Purpose
This section contains the 15 user-facing feature modules (plus the admin console and legal pages) that make up the AgriNexus farmer experience. Each module is a self-contained React component under `components/modules/` (with a corresponding thin Next.js route wrapper under `app/dashboard/`), calling its matching backend `/api/v1/*` endpoints.

### 2. Files and Folders
- `apps/web/components/modules/` (15 modules):
  - **Core:** `OverviewModule.tsx`, `AdvisorModule.tsx`, `DiseaseModule.tsx`, `SatelliteModule.tsx`
  - **Insights:** `WeatherModule.tsx`, `PricesModule.tsx`, `MandiModule.tsx`, `SchemesModule.tsx`, `SoilPredictionModule.tsx`, `CropRecommendationModule.tsx`
  - **Operations:** `CalendarModule.tsx`, `ShoppingModule.tsx`, `ExpensesModule.tsx`, `TimelineModule.tsx`, `ProfileModule.tsx`
- `apps/web/app/dashboard/*/page.tsx` — Standalone page wrappers for all 15 modules
- `apps/web/app/admin/page.tsx`, `apps/web/app/terms/page.tsx`, `apps/web/app/api-policy/page.tsx`
- `apps/web/public/specimens/` — Sample leaf images (`apple_rust.jpg`, `apple_scab.jpg`, `potato_late_blight.jpg`, `rice_healthy.jpg`, `tomato_late_blight.jpg`) used for one-click disease scanner demos

### 3. Entry Point & First Trace
- **Entry point:** Any module imported by `apps/web/app/page.tsx`; start with `apps/web/components/modules/DiseaseModule.tsx` or `CropRecommendationModule.tsx`.
- **Trace first:** Open **Disease Scanner** (`DiseaseModule.tsx`), pick a specimen image or upload a leaf photo → follow the `FormData` POST via `diseaseApi.post("/api/v1/disease/analyze", ...)` → inspect how `status` (`diagnosed`, `uncertain`, `crop_not_detected`, `image_quality_error`), `second_opinion`, and `gradcam_overlay` are rendered.

### 4. Inputs, Outputs & Connections
- **Inputs:** User form inputs, uploaded images, KML/GeoJSON files, selected farm IDs, and backend JSON payloads.
- **Outputs:** Interactive dashboards, charts/cards, forms, toast notifications (`toastStore`), and mutations to backend endpoints.
- **Connects to:** **Section 4** (mounted by `app/page.tsx`, uses `lib/api.ts`), **Section 6** (`SatelliteModule.tsx` embeds `FarmMap` and analysis panels), **Sections 1, 7, 9, and 10** (consumes their REST endpoints).

### 5. Env Vars, Config & External Services
- Inherits `NEXT_PUBLIC_API_URL` from `apps/web/lib/api.ts`.
- No direct browser calls to external ML/weather APIs (except map tiles in Section 6).

### 6. Three Questions You Should Be Able to Answer
1. Which modules depend on the farmer first having a saved `Farm` (with GPS or polygon boundary) vs. working standalone with manual form inputs?
2. How does `DiseaseModule.tsx` handle the different pipeline outcomes (`diagnosed`, `uncertain`, `crop_not_detected`) and why is the Grad-CAM overlay toggle currently hidden?
3. How do `SoilPredictionModule.tsx` and `CropRecommendationModule.tsx` differ in what they send to `/api/v1/soil/predict` vs. `/api/v1/crops/recommend`?

### 7. Known Weak Spots
- **No frontend automated tests:** There is no Jest/Vitest/Playwright setup in `apps/web/package.json`—UI regressions are only caught by `npm run web:lint`, `npm run web:build`, and manual testing.
- **Monolithic module components (**UNSURE** on exact line counts of all 15):** Complex modules like `DiseaseModule`, `SatelliteModule`, and `AdvisorModule` tend to combine API fetching, state management, and large JSX layouts in single files rather than shared hooks/sub-components.
- **Grad-CAM heatmap withheld:** `apps/backend/app/services/vision/pipeline.py` explicitly forces `gradcam_overlay = None` because the previous overlay was a color heuristic rather than real model attention, so the heatmap UI feature is inactive until real Grad-CAM is built.

---

## Section 6: Interactive Maps & Geospatial Geometry

### 1. Purpose
This section lets farmers draw, import (KML/KMZ/GeoJSON), view, and analyze exact field polygons on an interactive Leaflet map. On the backend, it validates/normalizes field geometries, computes geodesic areas (square meters, hectares, acres), partitions fields into micro-zones, and exposes real-data farm analysis panels.

### 2. Files and Folders
- **Frontend Map & Farm UI:**
  - `apps/web/components/map/FarmMap.tsx` — Leaflet map initialization, tile switching, polygon drawing, zone & barren-parcel rendering, `focusBounds`
  - `apps/web/components/map/LayerControl.tsx`, `MapControls.tsx`, `MapLegend.tsx`
  - `apps/web/components/farm/FarmAnalysisPanel.tsx` — Multi-spectral analysis, AI reasoning, efficiency roadmap display
  - `apps/web/components/farm/FieldRealDataPanel.tsx` — Real Sentinel-2 vegetation, SoilGrids estimates, agro-weather, and alerts display
  - `apps/web/components/modules/SatelliteModule.tsx` — Orchestrates map, farm selector, boundary import, and panels
- **Backend Geospatial & Boundary Parsing:**
  - `apps/backend/app/services/geospatial/geometry.py` — Geodesic area (`pyproj`/`shapely`), centroid, micro-zone partitioning
  - `apps/backend/app/services/realdata/geometry.py` — Canonical geometry parsing (`parse_field_geometry`, `centroid_latlon`, `geometry_key`, `GeometryError`)
  - `apps/backend/app/services/realdata/boundary_import.py` — KML/KMZ/GeoJSON boundary parser
  - `apps/backend/app/api/farms.py` — `/api/v1/farms/boundary/parse` and `POST /api/v1/farms/{farm_id}/boundary`
  - `apps/backend/app/api/satellite_maps.py` — `/api/v1/satellite-maps/farms/{farm_id}`, `/analyze-boundary`, area calculation endpoints

### 3. Entry Point & First Trace
- **Entry point:** `apps/web/components/map/FarmMap.tsx` (frontend) and `apps/backend/app/api/satellite_maps.py` (`GET /api/v1/satellite-maps/farms/{farm_id}` or `POST /api/v1/satellite-maps/analyze-boundary`).
- **Trace first:** Draw a polygon on `FarmMap.tsx` (or import a `.kml`/`.geojson` file) → `POST /api/v1/satellite-maps/analyze-boundary` → `calculate_geodesic_area()` + `partition_farm_into_zones()` → returned zones and `center` render back onto Leaflet's `layersGroupRef`.

### 4. Inputs, Outputs & Connections
- **Inputs:** User map clicks (`[lat, lon]`), uploaded KML/KMZ/GeoJSON files, stored `Farm.boundary_geojson` (`[lon, lat]` GeoJSON order).
- **Outputs:** Validated GeoJSON polygons, geodesic area (`hectares`, `acres`, `square_meters`), deterministic `geometry_key` hashes (used as cache keys), and zone GeoJSON overlays.
- **Connects to:** **Section 2** (`Farm.boundary_geojson`), **Section 5** (`SatelliteModule.tsx`), **Section 7** (passes field polygons into Sentinel-2 & SAR pipelines), **Section 10** (centroid passed to SoilGrids & Open-Meteo).

### 5. Env Vars, Config & External Services
- Python libraries: `shapely==2.0.6`, `pyproj==3.6.1`.
- Frontend map tiles: Browser fetches public basemap tiles (e.g., Esri/OSM/Carto—**UNSURE** of the exact tile URLs beyond line 120 of `FarmMap.tsx` without reading the rest of that file).

### 6. Three Questions You Should Be Able to Answer
1. What coordinate order does Leaflet use (`[lat, lon]`) versus GeoJSON (`[lon, lat]`), and where does the codebase convert between them?
2. Why does `realdata/geometry.py` compute a `geometry_key` hash, and what breaks if a farm's boundary is edited?
3. How does `FarmMap.tsx` avoid SSR crashes when importing `leaflet` inside Next.js?

### 7. Known Weak Spots
- **Global `window` callbacks in `FarmMap.tsx:79–82, 106–108`:** Drawing state (`__isDrawingActive`, `__onAddVertexCallback`) is stashed on `window` instead of React refs, which is fragile if two map instances ever mount or React StrictMode double-invokes effects.
- **Two parallel geometry modules:** Both `app/services/geospatial/geometry.py` and `app/services/realdata/geometry.py` exist with overlapping polygon responsibilities.
- **Lat/lon ordering traps:** `BoundaryAnalysisRequest` expects `[lon, lat]`, while Leaflet operates in `[lat, lon]`; any new map feature must be very careful about coordinate ordering.

---

## Section 7: Satellite & Remote Sensing Pipelines (Sentinel-2 Optical + Sentinel-1 SAR)

### 1. Purpose
This section acquires and processes Earth observation data for a farmer's field polygon across two parallel tracks: **real Sentinel-2 L2A optical imagery** (via Element84 STAC + windowed Cloud-Optimized GeoTIFF reads for NDVI/EVI/SAVI/NDWI) and a **Sentinel-1 C-SAR radar pipeline** (VV/VH backscatter, RVI, temporal deltas, and field condition classification). It also supports a synthetic demo provider and automated farm alerts/reasoning.

### 2. Files and Folders
- **Real Sentinel-2 Optical Pipeline (production-grade):**
  - `apps/backend/app/services/realdata/sentinel2.py` — Element84 STAC search, windowed `rasterio` COG reads, BOA reflectance conversion, SCL cloud/shadow masking, NDVI/EVI/SAVI/NDWI zonal stats, DB caching
  - `apps/backend/app/services/realdata/alerts.py` — Agronomic alert generation from vegetation/weather anomalies
  - `apps/backend/app/services/satellite_provider.py` — `SatelliteProvider` abstraction (`SentinelSatelliteProvider` + `DemoSatelliteProvider`)
- **Sentinel-1 SAR Pipeline:**
  - `apps/backend/app/api/satellite.py` — `GET /api/v1/satellite/field/{field_id}`
  - `apps/backend/app/services/sar/provider.py` — `Sentinel1STACProvider`
  - `apps/backend/app/services/sar/processor.py` — `SARFieldProcessor`
  - `ml/satellite/preprocessing/calibration.py`, `ml/satellite/features.py`, `ml/satellite/model.py`, `ml/satellite/inference.py`
- **Legacy / Supporting Satellite & Reasoning Services:**
  - `apps/backend/app/services/satellite.py`, `apps/backend/app/services/earth_intelligence.py`
  - `apps/backend/app/services/barren_land.py`, `apps/backend/app/services/satellite/barren_land.py`
  - `apps/backend/app/services/intelligence/farm_reasoning.py`
- **Tests:** `apps/backend/tests/test_realdata_sentinel2.py`, `test_satellite_pipeline.py`, `test_satellite_maps.py`, `test_realdata_alerts.py`

### 3. Entry Point & First Trace
- **Entry point:** `GET /api/v1/farms/{farm_id}/vegetation` (real Sentinel-2) and `GET /api/v1/satellite/field/{field_id}` (Sentinel-1 SAR).
- **Trace first:** Trace `apps/backend/app/services/realdata/sentinel2.py` (`get_vegetation_series`) — Element84 STAC search (`sentinel-2-l2a`, 365-day lookback, 7-day binning) → `ThreadPoolExecutor` windowed COG reads of `red`, `nir`, `green`, `blue`, `scl` → `to_reflectance()` → `scl_valid_mask()` → `compute_indices()` → cache persistence in `vegetation_index_observations`.

### 4. Inputs, Outputs & Connections
- **Inputs:** Field GeoJSON polygon (`Farm.boundary_geojson`), lookback dates, historical `SatelliteObservation` rows.
- **Outputs:** Time-series vegetation indices (`ndvi`, `evi`, `savi`, `ndwi`), per-zone stats, SAR condition diagnostics (`normal`, `vegetation_stress`, `excess_moisture`, `moisture_deficit`, `biomass_growth`), and structured AI farm reasoning.
- **Connects to:** **Section 2** (`VegetationIndexObservation`, `SatelliteObservation`, `EarthIntelligenceForecast`), **Section 6** (field polygons & map rendering), **Section 8** (`ml/satellite/`), **Section 10** (STAC APIs, Sentinel Hub).

### 5. Env Vars, Config & External Services
- `STAC_API_URL` (default `https://earth-search.aws.element84.com/v1`, no API key needed for public AWS Sentinel-2 L2A COGs).
- `SENTINEL1_STAC_URL` (default `https://earth-search.aws.element84.com/v1`).
- `SATELLITE_PROVIDER` (set to `"demo"` to force `DemoSatelliteProvider`).
- Optional `SENTINEL_HUB_CLIENT_ID` / `SENTINEL_HUB_CLIENT_SECRET` (used in `apps/backend/app/services/satellite.py` OAuth flow).
- GDAL/VSI curl env vars auto-configured in `sentinel2.py` (`GDAL_DISABLE_READDIR_ON_OPEN`, `VSI_CACHE`, etc.); requires `rasterio==1.4.3`.

### 6. Three Questions You Should Be Able to Answer
1. How does `sentinel2.py` avoid downloading gigabytes of full Sentinel-2 tiles when it only needs stats for a 2-hectare field?
2. What is the difference between `SentinelSatelliteProvider` (real Sentinel-2 COGs) and `DemoSatelliteProvider`, and when does the system silently fall back?
3. What is real vs. synthetic right now in the Sentinel-1 SAR pipeline (`sar/provider.py` + `sar/processor.py` + `ml/satellite/model.py`)?

### 7. Known Weak Spots
- **SAR `download()` is stubbed:** `Sentinel1STACProvider.search()` queries the real Element84 STAC catalog, **but `Sentinel1STACProvider.download()` (`sar/provider.py:121–136`) always returns hardcoded constants (`vv = -12.45`, `vh = -18.70`)**—it never reads actual Sentinel-1 GeoTIFF rasters.
- **SAR model is rule-based, not trained ML:** `ml/satellite/model.py` (`AgriculturalSARModel.predict`) uses hand-coded if/else thresholds rather than loading a trained RandomForest.
- **Overlapping satellite files:** There are four different satellite entry/service layers (`satellite.py`, `satellite_provider.py`, `realdata/sentinel2.py`, `sar/processor.py`) plus **two** `barren_land.py` files (`services/barren_land.py` and `services/satellite/barren_land.py` — **UNSURE** which one is obsolete without diffing both).
- **Cold-cache latency:** First-time Sentinel-2 fetches over 365 days can take tens of seconds (capped at `TIME_BUDGET_S = 120.0`), while the frontend default `api` Axios timeout is `15s`—so a cold request may time out on the first call and succeed on retry once cached.
- **Docker GDAL compatibility (UNSURE):** `apps/backend/Dockerfile` uses `python:3.10-slim` without installing `libgdal-dev`; `rasterio` relies on bundled manylinux wheels, which wasn't live-tested in Docker during this review.

---

## Section 8: ML Training Pipelines (Disease, Crop Gate, Soil, SAR)

### 1. Purpose
This section contains all offline model training, dataset loading, augmentation, and evaluation code under the top-level `ml/` folder and Colab notebooks. It produces the model checkpoints and `.joblib` artifacts consumed at runtime by the backend serving layer.

### 2. Files and Folders
- **Plant Disease Classifier (ConvNeXt-Base, 61 classes — primary vision model):**
  - `ml/disease/config.yaml`, `config_fast.yaml`, `config_full.yaml`
  - `ml/disease/model.py`, `dataset.py`, `transforms.py`, `train.py`, `train_expert_classifier.py`, `evaluate.py`
  - `colab_train_v2.ipynb`, `colab_training_notebook.ipynb`, `train_on_colab.ipynb`
  - Trained artifacts: `colab_trained/best_model.pth`, `colab_trained/class_mapping.json`, `colab_trained/gate1_model.pth`, `ml/disease/checkpoints/*`
- **Crop Relevance Gate (Gate 1 — binary crop vs. non-crop):**
  - `ml/crop_gate/config.yaml`, `model.py`, `dataset.py`, `train.py`, `evaluate.py`
  - `ml/crop_gate/checkpoints/crop_gate_training_report.json`
- **Soil Crop Recommendation Classifier (RandomForest, 22 crops + Mahalanobis OOD stats):**
  - `ml/soil/train.py`
  - Dataset: `datasets/soil recommendation/Crop_recommendation.csv`
  - Produced artifact: `apps/backend/app/services/artifacts/soil_crop_classifier.joblib` & `soil_crop_classifier.report.json`
- **SAR Classifier (Stub/Incomplete):**
  - `ml/satellite/config.yaml`, `train.py`, `evaluate.py`
- **Legacy backend training script:** `apps/backend/train_disease_model.py` (older EfficientNet-B0 script)

### 3. Entry Point & First Trace
- **Entry point:** `ml/soil/train.py` (fastest runnable local training pipeline) and `ml/disease/train.py` / `colab_train_v2.ipynb` (main vision training pipeline).
- **Trace first:** Run `python ml/soil/train.py --help` (read-only) and read `ml/soil/train.py` top-to-bottom—in ~175 lines it shows how AgriNexus bundles the fitted `RandomForestClassifier`, `feature_names` contract, validation metrics/ECE, and `mahalanobis_mean`/`mahalanobis_precision` OOD gate parameters into one `.joblib` artifact. Then inspect `ml/disease/config.yaml` and `ml/disease/train.py` to see the 3-phase ConvNeXt-Base training schedule.

### 4. Inputs, Outputs & Connections
- **Inputs:** `leaf_dataset/unified/` (PlantVillage + PlantDoc merged 61-class dataset), `sample images/` (OOD negatives), `datasets/soil recommendation/Crop_recommendation.csv`.
- **Outputs:** PyTorch `.pth` checkpoints + `class_mapping.json` (`colab_trained/` and `ml/disease/checkpoints/`), `soil_crop_classifier.joblib` (`apps/backend/app/services/artifacts/`), evaluation JSON reports.
- **Connects to:** **Section 9** (serving layer loads `colab_trained/best_model.pth`, `ml/disease/config.yaml`, and `soil_crop_classifier.joblib`).

### 5. Env Vars, Config & External Services
- YAML configs (`ml/disease/config.yaml`, `ml/crop_gate/config.yaml`, `ml/satellite/config.yaml`).
- PyTorch `2.8.0`, TorchVision `0.23.0`, scikit-learn `1.6.1`, NumPy `2.0.2`, joblib `1.5.3`.
- Disease training is designed for **Google Colab GPU** (BF16 AMP); soil training runs on CPU in seconds.

### 6. Three Questions You Should Be Able to Answer
1. Why does `ml/disease/config.yaml` use 3 training phases (`phase0_epochs`, `phase1_epochs`, `phase2_epochs`) with `layer_lr_decay` and Focal + Cross-Entropy loss?
2. What exact keys must exist inside `soil_crop_classifier.joblib` for `apps/backend/app/services/soil_model.py` to accept it?
3. Why is `gate1_enabled: false` set in `ml/disease/config.yaml` even though `colab_trained/gate1_model.pth` exists?

### 7. Known Weak Spots
- **Duplicated & bulky model checkpoints in the repo:** Model weights exist in multiple places (`colab_trained/best_model.pth`, `ml/disease/checkpoints/best_model.pth`, `app/services/leaf_disease_efficientnet.pth`, `apps/backend/app/services/leaf_disease_efficientnet.pth`), making it easy to update one and accidentally serve another.
- **`ml/satellite/train.py` is an unfinished stub:** If `ml/datasets/processed/sar_features.csv` is missing it logs `BLOCKED`, and even if the CSV existed, `main()` ends after a `logger.info` line without fitting or saving a model.
- **Gate 1 (`ml/crop_gate`) is disabled in `ml/disease/config.yaml` (`gate1_enabled: false`):** OOD rejection relies instead on background-class prediction, energy/entropy thresholds, and Gemini second-opinion routing.
- **Three Colab notebooks + two disease training scripts** (`train.py`, `train_expert_classifier.py`, `apps/backend/train_disease_model.py`)—only `colab_train_v2.ipynb` + `ml/disease/train.py` appear active (**UNSURE** whether `train_expert_classifier.py` is still used).

---

## Section 9: ML Serving & Inference (Vision, Soil & Crop Recommendation)

### 1. Purpose
This section executes all runtime ML predictions inside the FastAPI backend with strict input validation, Out-of-Distribution (OOD) safety gates, and confidence calibration. It powers three user-facing AI features: plant disease image diagnosis (ConvNeXt-Base + Gemini second opinion + offline fallback), soil health/crop prediction (RandomForest + Mahalanobis gate), and farm-aware crop recommendation (soil + weather + Indian cropping seasons).

### 2. Files and Folders
- **Plant Disease Vision Serving:**
  - `apps/backend/app/api/disease.py` — `POST /api/v1/disease/analyze` (+ scan feedback/history)
  - `apps/backend/app/services/vision/pipeline.py` — Master orchestration (`analyze_crop_image`: validation → ConvNeXt → monocot/low-confidence Gemini second opinion → fallback)
  - `ml/disease/inference.py` — `DiseaseInferenceEngine` (loads ConvNeXt-Base, energy/entropy/confidence checks, background rescue, monocot ambiguity flag)
  - `apps/backend/app/services/vision/image_validation.py` — Blur, exposure, resolution, corrupt-file checks
  - `apps/backend/app/services/vision/crop_gate.py`, `crop_classifier.py`, `disease_classifier.py` — Secondary/fallback vision stages
  - `apps/backend/app/services/disease.py` — Legacy disease service (**UNSURE** if still imported by any route)
- **Soil Prediction & Crop Recommendation Serving:**
  - `apps/backend/app/api/soil.py` — `POST /api/v1/soil/predict`, `GET /api/v1/soil/benchmarks`
  - `apps/backend/app/services/soil_model.py` — `@lru_cache` loader for `soil_crop_classifier.joblib` & `mahalanobis_distance()`
  - `apps/backend/app/services/soil_predictor.py` — Hard + Mahalanobis OOD gating, NPK/pH scoring, crop probabilities
  - `apps/backend/app/api/crops.py` — `POST /api/v1/crops/recommend`
  - `apps/backend/app/services/crop_recommender.py` — Combines `soil_model` + farm `SoilReport` + live weather + `crop_seasons.py` (Kharif/Rabi/Zaid/Perennial)
- **Tests:** `test_disease_api.py`, `test_image_validation.py`, `test_crop_gate.py`, `test_soil_prediction.py`, `test_crop_recommend.py`

### 3. Entry Point & First Trace
- **Entry point:** `POST /api/v1/disease/analyze` (`apps/backend/app/api/disease.py`) and `POST /api/v1/crops/recommend` (`apps/backend/app/api/crops.py`).
- **Trace first:** Send a leaf image to `POST /api/v1/disease/analyze` and step through `vision/pipeline.py::_analyze_crop_image()`:
  1. `validate_crop_image()` rejects corrupt/blurry/dark photos.
  2. `_get_convnext_engine().predict(img_pil)` runs ConvNeXt-Base (`ml/disease/inference.py`).
  3. If `monocot_triggered` or `conf < GEMINI_VERIFY_BELOW`, routes to `_analyze_with_gemini_vision()` for species-aware verification.
  4. Persists `ScanLog` + `ActivityLog` (only if not rejected as non-crop).

### 4. Inputs, Outputs & Connections
- **Inputs:** Uploaded leaf image bytes (`≤ 10MB`) + optional `crop_hint`; or soil NPK/pH/climate values + `farm_id` + `month`.
- **Outputs:** Structured diagnosis JSON (`status`, `crop`, `disease`, `confidence`, `second_opinion`, treatments) or ranked crop recommendations with OOD warnings and season-fit scores.
- **Connects to:** **Section 2** (`ScanLog`, `Farm`, `SoilReport`, `ActivityLog`), **Section 5** (`DiseaseModule`, `SoilPredictionModule`, `CropRecommendationModule`), **Section 8** (loads trained checkpoints), **Section 10** (Gemini Vision second opinion & Open-Meteo weather).

### 5. Env Vars, Config & External Services
- Thresholds in `app/core/config.py` (`CROP_GATE_THRESHOLD`, `CROP_CLASSIFIER_THRESHOLD`, `DISEASE_CLASSIFIER_THRESHOLD`) and `ml/disease/config.yaml`.
- Optional `GEMINI_API_KEY` / `GEMINI_MODEL` for vision second-opinion verification (works offline without it using ConvNeXt alone).
- Model files: `colab_trained/best_model.pth` (fallback `ml/disease/checkpoints/best_model.pth`) and `apps/backend/app/services/artifacts/soil_crop_classifier.joblib`.

### 6. Three Questions You Should Be Able to Answer
1. When ConvNeXt-Base predicts `corn` with 0.82 confidence, why does `pipeline.py` escalate to Gemini Vision—and whose answer wins if they disagree on crop vs. disease?
2. What are the two OOD layers protecting `/api/v1/soil/predict` and `/api/v1/crops/recommend` from returning confident nonsense on extreme NPK/pH inputs?
3. What happens on the very first `/api/v1/disease/analyze` request after server startup, and why does `apps/web/lib/api.ts` give it a 120-second timeout?

### 7. Known Weak Spots
- **Heavy synchronous CPU inference inside FastAPI:** `_get_convnext_engine()` lazily loads a ~1 GB ConvNeXt-Base checkpoint into process memory on the first request, and `analyze_crop` is declared `async def` while calling synchronous `analyze_crop_image()`—**blocking the Uvicorn event loop** for all other users during model load and inference.
- **Docker missing `colab_trained/` volume:** `docker-compose.yml` mounts `./ml:/app/ml` but not `./colab_trained`, so Docker silently falls back to `ml/disease/checkpoints/best_model.pth` (which may differ from `colab_trained/best_model.pth`).
- **Unauthenticated disease scan fallback:** `/api/v1/disease/analyze` uses `deps.get_current_active_user_optional`, meaning anonymous uploads can log `ScanLog` records under the fallback admin user (Section 3).
- **`google-generativeai` SDK deprecation:** `requirements.txt` uses `google-generativeai==0.8.5` (Google's legacy SDK, superseded by `google-genai`), and `pipeline.py` strips `gradcam_overlay` to `None` until real Grad-CAM is implemented.

---

## Section 10: External APIs & AI Advisory (Gemini, Open-Meteo, SoilGrids, STAC)

### 1. Purpose
This section encapsulates all outbound integrations with third-party data and AI providers—Google Gemini (conversational agronomy advisor + vision second opinion), Open-Meteo (forecast + 10-year historical agro-climate indices), ISRIC SoilGrids 2.0 (modeled soil property estimates), and Element84 STAC / Sentinel Hub. Each integration includes caching, timeouts, and graceful fallbacks when offline or missing keys.

### 2. Files and Folders
- **Google Gemini (Model Resolution & AI Agronomist Chat):**
  - `apps/backend/app/core/gemini.py` — Single source of truth for `GEMINI_API_KEY`, `GEMINI_MODEL`, and `resolve_gemini_model()` probing
  - `apps/backend/app/api/advisor.py` — `/api/v1/advisor/sessions`, `/chat`, `/feedback`
  - `apps/backend/app/services/advisor.py` — Chat response generation, domain guardrails, knowledge-base fallback
  - `apps/backend/app/services/fusion/advisor.py`, `apps/backend/app/services/fusion/context_engine.py` — Multi-signal farm context fusion for Gemini prompts
  - `apps/backend/scripts/check_gemini.py` — CLI smoke-test for Gemini key & model resolution
- **Open-Meteo Weather & Agro-Climate:**
  - `apps/backend/app/api/weather.py` — `GET /api/v1/weather/forecast`
  - `apps/backend/app/services/weather.py` — State/GPS forecast & microclimate advisories
  - `apps/backend/app/services/realdata/agro_weather.py` — GDD, 30-day water balance (`precip - FAO-56 ET0`), 10-year drought anomaly (`archive-api.open-meteo.com` + `api.open-meteo.com`, 6h cache)
- **ISRIC SoilGrids 2.0:**
  - `apps/backend/app/services/realdata/soilgrids.py` — WCS (`https://maps.isric.org/mapserv`) 7×7 neighbourhood sampling across 0–30 cm depths, unit conversions, USDA texture triangle classification (never overwrites lab reports)
  - `apps/backend/app/services/satellite.py` — Older SoilGrids REST + Sentinel Hub helpers
- **Tests:** `test_advisor_guardrail.py`, `test_realdata_weather.py`, `test_realdata_soil.py`, `apps/backend/scripts/demo_real_data.py`

### 3. Entry Point & First Trace
- **Entry point:** `apps/backend/app/core/gemini.py` (`resolve_gemini_model()`) and `apps/backend/app/api/advisor.py` (`POST /api/v1/advisor/chat`).
- **Trace first:** Run `python apps/backend/scripts/check_gemini.py` to see how `gemini.py` probes candidate models and caches the first working model. Then trace `GET /api/v1/farms/{farm_id}/soil-estimate` → `realdata/soilgrids.py` to see WCS neighbourhood sampling and `soil_estimate_cache` persistence.

### 4. Inputs, Outputs & Connections
- **Inputs:** User chat messages + assembled farm/scan/weather/SAR context; field centroid `(lat, lon)`; sowing date.
- **Outputs:** Grounded agronomy advice (`ChatMessage`), weather forecasts & GDD/drought indices (`WeatherIndexSnapshot`), modeled soil texture/pH/SOC/CEC estimates (`SoilEstimateCache`).
- **Connects to:** **Section 2** (persists chat history and API caches), **Section 5** (`AdvisorModule`, `WeatherModule`, `FieldRealDataPanel`), **Section 6** (uses `centroid_latlon` from field polygons), **Section 7** (shares Element84 STAC & feeds alerts), **Section 9** (`vision/pipeline.py` calls `gemini.py`; `crop_recommender.py` calls `weather.py`).

### 5. Env Vars, Config & External Services
- `GEMINI_API_KEY`, `GEMINI_MODEL` (optional override; loaded from shell env, `apps/backend/.env`, or repo `.env`).
- **Open-Meteo** (`api.open-meteo.com`, `archive-api.open-meteo.com`) — free, no API key.
- **ISRIC SoilGrids 2.0 WCS** (`maps.isric.org/mapserv`) — free, no API key.
- **Element84 Earth Search STAC** (`earth-search.aws.element84.com/v1`) — free, no API key.
- Optional `SENTINEL_HUB_CLIENT_ID` / `SENTINEL_HUB_CLIENT_SECRET` (legacy `services/satellite.py`).

### 6. Three Questions You Should Be Able to Answer
1. Why does `realdata/soilgrids.py` use the WCS endpoint (`maps.isric.org/mapserv`) with a 7×7 pixel neighbourhood instead of the ISRIC REST API?
2. How does `gemini.py::resolve_gemini_model()` handle retired or restricted Gemini model IDs, and what happens if `GEMINI_API_KEY` is unset?
3. How does `realdata/agro_weather.py` compute the drought anomaly, and why does its docstring explicitly clarify it is "SPEI-like, not a fitted SPEI"?

### 7. Known Weak Spots
- **Startup/first-call latency from `resolve_gemini_model()`:** Probing candidate models sequentially with a 20s timeout per candidate can stall the first Gemini request significantly if early candidates in `MODEL_CANDIDATES` (`gemini-2.5-flash-lite`, etc.) fail or are unavailable for your API key.
- **Unverified future model names in `MODEL_CANDIDATES` (`gemini.py:35–37`):** Lists `gemini-3.5-flash-lite`, `gemini-3.6-flash`, `gemini-3.8-flash` (**UNSURE** whether all of those IDs exist on the live Gemini API; failed ones add latency before reaching `gemini-flash-latest`).
- **Legacy `services/satellite.py` still calls the broken SoilGrids REST URL** (`rest.isric.org/soilgrids/v2.0/properties/query`), whereas `realdata/soilgrids.py` explicitly notes that REST returned all-null values in testing and switched to WCS.
- **Deprecated Gemini SDK:** Uses `google-generativeai==0.8.5` rather than `google-genai`.
- **Two advisor service files** (`services/advisor.py` and `services/fusion/advisor.py` — **UNSURE** if `services/fusion/advisor.py` is called by `services/advisor.py` or only by a separate code path).

---

## Dependency Map Between Sections

```mermaid
flowchart TD
    S4["4. Frontend Shell & Data Layer"] --> S3["3. Auth & Session Security"]
    S4 --> S5["5. Dashboard UI Modules"]
    S5 --> S6["6. Maps & Geospatial"]

    S4 --> S1["1. Backend FastAPI Gateway"]
    S5 --> S1
    S6 --> S1

    S1 --> S3
    S1 --> S2["2. Database & Models"]
    S3 --> S2

    S1 --> S7["7. Satellite Pipelines (S2 & SAR)"]
    S1 --> S9["9. ML Serving (Vision, Soil, Crops)"]
    S1 --> S10["10. External APIs & AI Advisor"]

    S7 --> S6
    S7 --> S2
    S7 --> S10

    S9 --> S2
    S9 --> S10
    S8["8. ML Training (Offline)"] -. "produces .pth & .joblib artifacts" .-> S9
    S8 -. "SAR model/rules" .-> S7

    S10 --> S2
    S10 --> S6
```

**Key coupling takeaways:**
- **Sections 1, 2, and 3** are the core foundation—nearly every other section depends on them.
- **Section 8 (ML Training)** is decoupled at runtime: it only connects to **Section 9** through artifact files (`.pth`, `class_mapping.json`, `.joblib`).
- **Section 10 (External APIs)** is a shared provider layer consumed by **Sections 7, 9, and 1**.
- **Section 6 (Maps & Geospatial)** straddles frontend (`FarmMap.tsx`) and backend (`geometry.py`), acting as the bridge between user-drawn fields and **Sections 7 & 10**.

---

## Recommended Study Order

Follow this order so each sitting builds directly on concepts you already know (roughly 1 sitting per section):

1. **Section 2 — Database & Models** *(Start here)*
   Learn the nouns of the system first (`User`, `Farm`, `SoilReport`, `ScanLog`, `VegetationIndexObservation`, `ChatMessage`). Everything else reads and writes these tables.
2. **Section 1 — Backend API & Core Services**
   See how `main.py` wires the 17 routers, CORS, and startup scripts, and trace a simple CRUD lifecycle (`farms.py`).
3. **Section 3 — Auth & Session Security**
   Understand JWT issuance, `deps.py`, and `authStore.ts`—and note the security weak spots here early so you can prioritize fixing them before deployment.
4. **Section 4 — Frontend Structure & Data Layer**
   Understand the Next.js shell, `app/page.tsx` module switcher, and `lib/api.ts` interceptors.
5. **Section 5 — Dashboard UI Pages & Feature Modules**
   Pick 2–3 representative modules (`OverviewModule`, `DiseaseModule`, `CropRecommendationModule`) to learn the UI pattern; skim the rest as needed.
6. **Section 10 — External APIs & AI Advisory**
   Study `gemini.py`, `realdata/agro_weather.py`, and `realdata/soilgrids.py` so you know what live third-party data feeds the rest of the platform.
7. **Section 6 — Interactive Maps & Geospatial Geometry**
   Learn how Leaflet polygons become validated GeoJSON boundaries, geodesic areas, and cacheable `geometry_key` hashes.
8. **Section 7 — Satellite & Remote Sensing Pipelines**
   Focus first on `realdata/sentinel2.py` (the real COG pipeline), then contrast it with `sar/processor.py` and `satellite_provider.py` so you know exactly what is real vs. demo/stubbed.
9. **Section 9 — ML Serving & Inference**
   Trace `vision/pipeline.py` + `ml/disease/inference.py` and `soil_model.py` + `crop_recommender.py` to understand how models, OOD gates, and Gemini second opinions behave at request time.
10. **Section 8 — ML Training Pipelines** *(Study last)*
    Once you know how artifacts are served, read `ml/soil/train.py` and `ml/disease/train.py` / `colab_train_v2.ipynb` so you can retrain and ship updated models confidently.
