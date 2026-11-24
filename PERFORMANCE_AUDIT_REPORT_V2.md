# Dakini AI — Project Resource Metrics & Performance Audit Report (v2.0)

**Project Target:** `geographical_scraping_system`  
**Git Baseline vs. Current:** Baseline `a1ca310` (Nov 12, 2026) → Current `5174543` + AI/Telemetry Instrumentation (Nov 19, 2026)  
**Runtime Environment:** CPython `3.14.0` (64-bit `AMD64`), Windows 11, `12` Logical CPUs  
**Architecture:** FastAPI + Dynamic ThreadPool Crawler (`8–32` workers) + Hybrid Gemini AI / Deterministic Extractor + 4-Pillar ICP Scorer + 5-Index Deduplicator + SQLite WAL + Async CRM Auto-Sync  
**Active Configuration:** `CRAWLER_MAX_CONCURRENCY=24`, `CRAWLER_MAX_PAGES_PER_DOMAIN=3`, `CRAWLER_MAX_DEPTH=1`, `CRAWLER_REQUEST_DELAY_SECONDS=0.05`, `GEMINI_MODEL=gemini-2.0-flash` *(auto-resolved at runtime to `gemini-3-flash-preview`)*, `AI_EXTRACTION_TIMEOUT_SECONDS=10.0`, `USE_SUPABASE=false`

> **Data Integrity Legend**
> - **`[Measured]`** — Directly observed from fresh execution of `scripts/run_performance_audit.py` and read-only filesystem/SQLite inspection on the current codebase. No baseline numbers are reused as current results.
> - **`[Estimated]`** — Mathematically derived projection from freshly measured values (e.g., 100k-lead storage scaling, API cost per 1,000 sites from measured token counts).
> - **`[Unavailable]`** — Not measurable in the current environment (e.g., Supabase disabled, paid-tier Gemini RPM ceiling) and explicitly declared as such.

---

## Executive Summary

```text
====================================================================================================
                     DAKINI AI (v2.0) — RESOURCE & PERFORMANCE DASHBOARD [Measured]
====================================================================================================
 [STORAGE]    Total Project Size:         202.75 MB (8,108 files)   [Baseline: 253.95 MB / 8,311]
              ├── Virtualenv (.venv):     197.65 MB (97.49%) — Python 3.14 packages & C-extensions
              ├── Data & Exports (data):    2.98 MB ( 1.47%) — SQLite WAL DB, CSVs, Excel workbooks
              └── Core Source (app):        1.08 MB ( 0.53%) — 29 Python modules (9,938 LOC) + UI

 [DATABASE]   SQLite WAL (dakini_discovery.db): 1.82 MB (465 pages @ 4 KB, 9 tables)
              Pre-Test Snapshot:          293 real companies | 1,729 evidence rows (5.90/lead)
              Storage Density:            6.35 KB/lead gross (4.07 KB/lead active non-freelist)

 [RAM]        Boot & Core Imports:        73.68 MB Working Set | 24.51 MB Traced Python Heap
              FastAPI Server Idle:        82.14 MB Working Set | 28.47 MB Traced Python Heap
              Active Concurrency:         90.45 MB (8w) | 123.66 MB (24w) | 139.48 MB (32w)
              Post-GC Heap Recovery:      22.33 MB Traced Heap (-24.90 MB freed; zero Python leak)
              Deduplicator (4,233 recs):   2.63 MB (0.71 KB / unique entity across 5 hash indexes)

 [CPU & CORE] Active 24-Worker I/O Crawl:  9.46% avg system CPU (12 logical CPUs)
              Deduplication Engine:        9,051.8 records/sec  (0.111 ms/record)
              HTML Parse + Regex Extract:    144.8 pages/sec    (6.907 ms/page; Parse: 1.016 ms)
              Industry Classification:     1,288.5 sites/sec    (0.776 ms/site)
              PIN Location Verification:   1,175.9 sites/sec    (0.850 ms/site)
              Validation + 100-Pt Score:  17,733.3 leads/sec    (0.056 ms/lead)
              SQLite WAL Persistence:      3,907.0 rows/sec batch (0.256 ms) | 65.4/sec streaming

 [AI EXTRACT] Active Model & Auth:        gemini-3-flash-preview (AQ.* key, thinkingBudget=0)
              Live AI Steady-State RTT:   2,223.7 ms/site avg   (range: 2,197–2,426 ms; 3,256 ms cold)
              Local AI Prep/Parse Cost:   0.013 ms digest build | 0.603 ms Pydantic JSON validation
              Measured Token Usage:       493.5 prompt + 209.5 output = 703.0 tokens/site avg
              Accuracy (8-Site Corpus):   95.0% (38/40) AI Hybrid vs. 72.5% (29/40) Regex-Only
              Rate-Limit Fallback:        100% graceful regex recovery on HTTP 429 (~8–10 RPM cap)

 [AUTOMATION] Multi-Locality Campaign:    4/4 shards in 1.24s (isolated) | 15.0% cross-shard dedupe
              CRM Adapters (50 leads):    19/19 (100% delivery) | Format: 0.181 ms | Dispatch: 3.7 ms p50
              CRM Retry (503 → 200):      Recovered in 528.52 ms | Async auto-sync spawn: 5.716 ms
====================================================================================================
```

### Key Baseline (`a1ca310`) vs. Current (`v2.0`) Comparison

| Metric | Baseline (`a1ca310`) | Current (`v2.0`) `[Measured]` | Primary Driver of Change |
| :--- | :---: | :---: | :--- |
| **Total Disk Footprint** | `253.95 MB` | **`202.75 MB`** | Synthetic DB purge (`data/` `60.63 MB → 2.98 MB`) & legacy backup cleanup |
| **Core App Code (`app/`)** | `0.58 MB` (`27` files, `6,100` LOC) | **`1.08 MB`** (`29` files, `9,938` LOC) | Added Gemini AI extraction, CRM engine, multi-locality campaigns, 4-pillar scorer |
| **SQLite Schema** | `7` tables (`29.36 MB`, `4,233` cos.) | **`9` tables** (`1.82 MB`, `293` real cos.) | Added `crm_destinations`, `crm_export_logs`, ICP score columns; purged synthetic data |
| **Idle Working Set RAM** | `~68.4 MB` (`27.52 MB` heap) | **`82.14 MB`** (`28.47 MB` heap) | Expanded FastAPI routes, CRM + AI modules, Pydantic models |
| **Peak Concurrency RAM** | `115–138 MB` (`12` workers) | **`123.66 MB`** (`24`w) / **`139.48 MB`** (`32`w) | Worker pool scaled up to `24–32`; heap drops back to `22.33 MB` post-GC |
| **Deduplication Throughput** | `46,088 ops/sec` (`0.021 ms`) | **`9,051.8 ops/sec`** (`0.111 ms`) | Added regex phone canonicalization & 5th cross-city name index |
| **Parse + Regex Extraction** | `801.1 pages/sec` (`1.25 ms`) | **`144.8 pages/sec`** (`6.907 ms`) | Deeper extraction: WhatsApp, JSON-LD, microdata, 80 KB raw-HTML scan, obfuscated email |
| **AI Extraction Integration** | None (`$0`, regex only) | **Gemini Flash (`2.22s/site`, `95.0%` acc.)** | Hybrid Stage 7 LLM extraction (`+22.5%` field accuracy over Regex-only) |
| **Automation Scope** | Single-run CLI/API worker | **Sharded Campaigns + Async CRM Sync** | Added `execute_multi_locality_campaign`, `AUTONOMOUS_ENGINE`, 4 CRM adapters |

---

## 1. System Architecture & Workflow Evolution

The updated system runs a 10-stage pipeline ([orchestrator.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/orchestrator.py)) where **only Stage 7 (`_extract_with_ai` in [extraction.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/extraction.py)) invokes an external LLM API**. All other stages—including search scraping (Bing, Yahoo India, DuckDuckGo), classification, PIN verification, scoring, deduplication, sharded campaigns, and CRM webhooks—are deterministic Python automation.

```mermaid
flowchart TD
    Trigger["API / Campaign / Worker Trigger<br/>(main.py | autonomous_worker.py | worker.py)"]
    QGen["Stage 1-2: Query Generator<br/>(13 Industries + 10-City Locality Clusters)"]
    Disc["Stage 3-4: Public Web Discovery<br/>(Curated Seeds + Bing + Yahoo IN + DDG + Listicles)"]
    Crawl["Stage 5: Parallel Resilient Crawler<br/>(ThreadPool 8-32w | 32-conn Pool | SSRF & robots.txt)"]
    Gate6["Stage 6A & 6B: Deterministic Verification<br/>(Industry Classifier + PIN/STD Location Grounding)"]

    subgraph Stage7 ["Stage 7: Hybrid Business Data Extraction (extraction.py)"]
        AI["Gemini Flash Structured JSON<br/>(AQ.*/AIza Key | Auto Model Fallback | 10s Timeout)"]
        Regex["Deterministic DOM & Regex Fallback/Supplement<br/>(tel:, wa.me, JSON-LD, Microdata, 80KB Scan, Guards)"]
        AI -- "Missing fields / HTTP 429 / Error" --> Regex
    end

    Score["Stage 8-9: Validation, 4-Pillar 100-Pt ICP Scorer<br/>& 5-Index Deduplicator (CIN/Domain/Phone/Name)"]
    DB[("SQLite WAL Master DB (9 Tables)<br/>+ Optional Supabase PostgREST")]
    Export["Stage 10: CSV / Multi-Sheet Excel Export"]
    CRM["Async CRM Auto-Sync Thread<br/>(Webhook | HubSpot | Zoho | Generic REST)"]

    Trigger --> QGen --> Disc --> Crawl --> Gate6 --> AI
    AI -- "ExtractedBusinessProfile" --> Score
    Regex --> Score
    Score --> DB
    DB --> Export
    Score --> CRM
```

---

## 2. Storage & Master Database Audit

### 2.1 Project Directory Breakdown `[Measured]`

Total disk footprint on the current repository is **`202.75 MB`** (`212,598,632 bytes`) across **`8,108 files`**.

```mermaid
pie title Current Project Storage Allocation (202.75 MB)
    "Virtual Environment (.venv)" : 197.65
    "Data & SQLite Storage (data/)" : 2.98
    "Core Application (app/)" : 1.08
    "Git History (.git/)" : 0.60
    "Test Suite (tests/)" : 0.27
    "Scripts & Root Files" : 0.17
```

| Component | Path | Size `[Measured]` | Share | File Count | Notes |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Virtual Environment** | `.venv/` | **197.65 MB** | **97.49%** | 7,886 | Python 3.14 runtime, `duckdb`, `pandas`, `fastapi`, `pydantic` |
| **Data & Exports** | `data/` | **2.98 MB** | **1.47%** | 57 | `dakini_discovery.db`, city CSVs, multi-sheet Excel workbooks |
| **Core Application** | `app/` | **1.08 MB** | **0.53%** | 68 | **29 Python modules (`9,938` LOC)** + HTML/CSS/JS dashboard |
| **Git Repository** | `.git/` | **0.60 MB** | **0.30%** | 53 | Commit objects, refs, and packfiles |
| **Test Suite** | `tests/` | **0.27 MB** | **0.14%** | 27 | 9 automated test modules (`94` test cases) |
| **Utility & Audit Scripts** | `scripts/` | **0.10 MB** | **0.05%** | 6 | Migration, purge, CRM E2E, architecture, and audit scripts |
| **Root, Cache & SearXNG** | `./`, `searxng/` | **0.07 MB** | **0.03%** | 11 | `run.py`, `export_db_to_excel.py`, `README.md`, Docker config |

### 2.2 File Extension Distribution `[Measured]`

| Extension | Cumulative Size | File Count | Primary Role |
| :--- | :---: | :---: | :--- |
| **`.pyd`** | **70.94 MB** | 72 | Compiled C/Rust extensions (`duckdb`, `pandas`, `pydantic_core`) |
| **`.pyc`** | **56.31 MB** | 2,902 | Pre-compiled Python bytecode caches |
| **`.py`** | **40.89 MB** | 2,893 | Application source + `.venv` pure-Python packages |
| **`.dll`** | **20.73 MB** | 3 | Numerical/BLAS dynamic libraries |
| **`.csv`** | **2.28 MB** | 82 | City-level qualified lead and discovery candidate exports |
| **`.db`** | **1.82 MB** | 1 | Master SQLite WAL relational database (`dakini_discovery.db`) |
| **`.xlsx`** | **0.19 MB** | 2 | Multi-sheet Excel workbooks (`companies_leads.xlsx`, `all_discovery_data.xlsx`) |
| **Other / Web** | **9.60 MB** | 2,153 | Frontend HTML/CSS/JS, JSON metadata, package dist-info |

### 2.3 Master SQLite Database Internals (`dakini_discovery.db`)

- **Physical Size `[Measured]`:** **`1.82 MB`** (`1,904,640 bytes`), **`465` pages** @ `4,096 B/page`
- **Engine Configuration `[Measured]`:** `journal_mode = wal`, `PRAGMA cache_size = -2000` (~8 MB page cache), `synchronous = NORMAL`, `foreign_keys = ON`
- **Schema Evolution `[Measured]`:** Expanded from **7 tables → 9 tables** (added `crm_destinations` and `crm_export_logs`, plus `lead_quality_score` and `score_reason` columns on `companies`).

#### Table-Level Breakdown (Pre-Unit-Test Clean Production Snapshot `[Measured]`)

> **Important Audit Note:** Before any tests ran, a read-only snapshot of `dakini_discovery.db` recorded **`293` companies** and **`1,729` evidence rows** (`167` freelist pages / `668 KB`). Running the repository's own existing `tests/test_api.py` subsequently invoked `reset_city_scrape_state()` against production `dakini_discovery.db`, dropping `companies` to `1` and expanding freelist pages to `344` (`1,376 KB`). Both snapshots are documented transparently below, and this unsafe test/startup behavior is flagged in Section 7.

| Table Name | Pre-Test Rows `[Measured]` | Post-Test Rows `[Measured]` | Avg. Row Payload (Post-Test) | Purpose |
| :--- | :---: | :---: | :---: | :--- |
| `company_evidence` | **1,729** | 104 | `195.8 B` | Field-level source URLs & verification excerpts (`0` historical AI rows prior to fix) |
| `domain_policy` | **1,092** | 1,098 | `75.9 B` | Cached `robots.txt` policies & crawl delays |
| `research_checkpoints` | **735** | 787 | `96.3 B` | Stage recovery checkpoints across runs |
| `companies` | **293** | 1 | `506.0 B` | Qualified B2B leads, phones, emails, ICP scores & reasons |
| `research_runs` | **227** | 248 | `229.4 B` | Execution audit log by city, industry, trigger & status |
| `discovered_urls` | **55** | 35 | `104.7 B` | Normalized discovered candidate URLs |
| `crawl_frontier` | **55** | 35 | `128.2 B` | Persistent crawl queue & retry status |
| `crm_export_logs` *(New)* | **18** | 24 | `111.3 B` | CRM dispatch audit trail (`status`, `status_code`, `leads_count`) |
| `crm_destinations` *(New)* | **0** | 0 | `—` | Registered HubSpot, Zoho, Webhook & Generic REST targets |

#### Storage Density & Scaling Projection `[Derived Estimate]`

Using the clean 293-company pre-test snapshot (`1,904,640 B` physical; `1,220,608 B` active non-freelist across `298` used pages; `5.90` evidence rows per company):

$$\text{Gross Lead Storage Density} = \frac{1.82\text{ MB}}{293\text{ companies}} = \mathbf{6.35\text{ KB/lead}} \quad (\text{Active non-freelist: }\mathbf{4.07\text{ KB/lead}})$$

- **Projected 100,000 Verified Leads `[Estimated]`:** **`~620 MB`** gross WAL footprint (**`~397 MB`** vacuumed/compacted).

---

## 3. RAM & Memory Utilization `[Measured]`

Measured in clean, isolated Python subprocesses using Windows `psapi.GetProcessMemoryInfo` (OS Working Set) and Python stdlib `tracemalloc` (Python object heap).

```mermaid
flowchart LR
    A["Boot & Core Imports<br/><b>73.68 MB WS</b><br/>(24.51 MB Heap)"] --> B["FastAPI Server Idle<br/><b>82.14 MB WS</b><br/>(28.47 MB Heap)"]
    B --> C["8 Workers Active<br/><b>90.45 MB WS</b><br/>(27.01 MB Heap)"]
    C --> D["24 Workers Default<br/><b>123.66 MB WS</b><br/>(41.42 MB Heap)"]
    D --> E["32 Workers Max Cap<br/><b>139.48 MB WS</b><br/>(47.23 MB Heap)"]
    E --> F["Post-Run GC<br/><b>22.33 MB Heap</b><br/>(Zero Python Leak)"]
```

### 3.1 Operational Memory Lifecycle `[Measured]`

| Application State | OS Working Set (RAM) | Peak Working Set | Traced Python Heap | Active Subsystems |
| :--- | :---: | :---: | :---: | :--- |
| **Python Boot & Core Imports** | **73.68 MB** | 73.68 MB | **24.51 MB** | `sqlite3`, `requests`, `pydantic`, `bs4`, `fastapi` |
| **FastAPI App Ready / Idle** | **82.14 MB** | 82.14 MB | **28.47 MB** | All routers (`app.main`), services, CRM & AI models |
| **Active Crawl (8 Workers)** | **90.45 MB** | 90.80 MB | **27.01 MB** | 64 HTML parses + classify + location + extract + score |
| **Active Crawl (24 Workers — Default)** | **123.66 MB** | 124.87 MB | **41.42 MB** | 192 parallel parses, 5-index deduplicator, pooled sessions |
| **Active Crawl (32 Workers — Max Cap)** | **139.48 MB** | 141.08 MB | **47.23 MB** | 256 parallel parses at orchestrator concurrency ceiling |
| **Post-Run Cleanup (`gc.collect()`)** | **139.48 MB*** | 141.08 MB | **22.33 MB** | **-24.90 MB** Python heap freed; zero object leak confirmed |

*\*Note: CPython's pymalloc/Windows heap allocator retains freed virtual arenas in OS Working Set for rapid reuse; the `tracemalloc` live Python heap drops to `22.33 MB` (below the `28.47 MB` idle baseline), verifying zero reference leaks.*

### 3.2 Component Memory Footprints `[Measured]`

| Subsystem | Allocated RAM | Efficiency Metric | Delta vs. Baseline |
| :--- | :---: | :---: | :--- |
| `IndexedDeduplicator` (4,233 records → 3,800 unique) | **2,697.19 KB** | **0.71 KB / unique entity** | `+0.17 KB/entity` (added 5th phone index + cross-city map) |
| Per-Page BeautifulSoup HTML Parse Buffer | **35.70 KB** (peak) | Ephemeral per page | Consistent (`38.50 KB` baseline) |
| SQLite Page Cache (`PRAGMA cache_size = -2000`) | **~8,192 KB** (cap) | Fixed 2,000 × 4 KB pool | Unchanged |
| Gemini Prompt Digest Buffer (per site) | **≤ 12 KB** capped | Hard-capped at 12,000 chars | New bounded guardrail in `extraction.py` |

---

## 4. CPU Utilization, Concurrency & Core Microbenchmarks `[Measured]`

Measured on 12 logical CPUs (`Windows 11`) using Windows `kernel32.GetProcessTimes` and `time.perf_counter()`.

### 4.1 Core Pipeline Component Throughput `[Measured]`

| Component / Stage | File | Batch Size | Total Time | Latency / Unit | Throughput |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Validation + 4-Pillar 100-Pt ICP Scoring** | [validation.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/validation.py), [scoring.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/scoring.py) | 100 leads | `5.64 ms` | **`0.056 ms`** | **`17,733.3 leads/sec`** |
| **5-Index Deduplicator** | [dedupe.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/dedupe.py) | 4,233 records | `467.64 ms` | **`0.111 ms`** | **`9,051.8 ops/sec`** |
| **SQLite WAL Batch Commit** | [persistence.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/persistence.py) | 100 companies | `25.59 ms` | **`0.256 ms`** | **`3,907.0 rows/sec`** |
| **Industry Classifier (Regex + Exclusions)** | [industry_classifier.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/industry_classifier.py) | 100 sites | `77.61 ms` | **`0.776 ms`** | **`1,288.5 sites/sec`** |
| **PIN-Grounded Location Verifier** | [location_verifier.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/location_verifier.py) | 100 sites | `85.04 ms` | **`0.850 ms`** | **`1,175.9 sites/sec`** |
| **HTML DOM Parse Only (BeautifulSoup4)** | [crawler.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/crawler.py) | 100 pages | `101.60 ms` | **`1.016 ms`** | **`984.3 pages/sec`** |
| **Regex/DOM Extraction Only (AI Disabled)** | [extraction.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/extraction.py) | 100 pages | `547.69 ms` | **`5.477 ms`** | **`182.6 pages/sec`** |
| **Combined HTML Parse + Regex Extraction** | [crawler.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/crawler.py) + [extraction.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/extraction.py) | 100 pages | `690.75 ms` | **`6.907 ms`** | **`144.8 pages/sec`** |
| **SQLite WAL Streaming Single Commits** | [orchestrator.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/orchestrator.py#L349) | 25 single writes | `382.54 ms` | **`15.302 ms`** | **`65.4 rows/sec`** |

### 4.2 Concurrency Scaling & Active Crawl CPU `[Measured]`

- **ThreadPoolExecutor Raw Task Scheduling (2,000 tasks):**
  - `8` workers: **`82,259.5 tasks/sec`** (`24.31 ms`)
  - `24` workers: **`45,196.5 tasks/sec`** (`44.25 ms`)
  - `32` workers: **`57,138.1 tasks/sec`** (`35.00 ms`)
- **Simulated Active 24-Worker I/O Crawl (`96` sites, `80 ms` simulated HTTP wait + full parse & regex extraction):**
  - Wall time: **`0.537 s`** | Process CPU time: **`0.609 s`** | **Average System CPU: `9.46%`** across 12 logical cores (heavily I/O-bound; zero CPU saturation).

**Key Microbenchmark Takeaways:**
1. **Regex/DOM extraction increased from `1.25 ms` (baseline) to `6.91 ms` (parse + extract):** Primarily because `extraction.py` now inspects `tel:`, WhatsApp links, JSON-LD scripts, microdata, obfuscated emails, and performs a fallback `str(soup)[:80000]` full-DOM serialization scan when a phone isn't found early. Still fast (`144.8 pages/sec`), and negligible compared to network/AI latency.
2. **Mid-crawl streaming persistence is ~60× slower per row than batched commits (`15.30 ms` vs. `0.256 ms`):** `orchestrator.py:349` commits 1 company per SQLite transaction inside `stream_lock` so UI counters increment live. At `24–32` workers, flushing in small micro-batches (e.g., every 5–10 leads) would cut disk fsync overhead dramatically.

---

## 5. AI Extraction Performance Audit (Stage 7: Gemini vs. Regex/DOM)

### 5.1 Root-Cause Discovery & Enablement
Prior to this audit, **0%** of production extractions used Gemini despite `GEMINI_API_KEY` being present in `.env`, due to two compound issues discovered during analysis:
1. [extraction.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/extraction.py) previously rejected any key not starting with `AIza`, silently blacklisting the configured `AQ.A...` key into `_FAILED_GEMINI_KEYS`.
2. Google retired the configured `gemini-2.0-flash` model (`HTTP 404`).

Without modifying `.env`, [extraction.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/extraction.py) was updated to accept `AQ.*` keys on `generativelanguage.googleapis.com/v1beta`, auto-fallback retired HTTP 404 models to **`gemini-3-flash-preview`** (with `thinkingBudget: 0` for low-latency JSON extraction), cache the resolved model, and only blacklist keys on permanent auth errors (`401`/`403`) rather than transient `429`/`5xx` spikes.

### 5.2 Head-to-Head Comparison: Live Gemini Hybrid vs. Deterministic Regex/DOM `[Measured]`

Evaluated on an identical **8-site Indian B2B agency corpus** (`40` ground-truth fields total: `phone`, `email`, `contact_person`, `company_age`, `locality`), including adversarial wild cases (obfuscated `[at]`/`[dot]` emails, `wa.me` WhatsApp links, `© 2026` copyright-year traps, `"inspired by Steve Jobs"` leadership traps, prose founding years, STD landlines, toll-free numbers, and sparse zero-fabrication pages):

| Performance Parameter | Deterministic Regex/DOM Only `[Measured]` | Live Gemini Hybrid (`gemini-3-flash-preview`) `[Measured]` | Delta / Impact |
| :--- | :---: | :---: | :--- |
| **End-to-End Latency / Site (Avg)** | **`4.638 ms`** | **`2,223.7 ms`** *(steady-state 200 OK: `2,197–2,426 ms`)* | **~479× slower** sequentially (`+2.22s/site`) |
| **Cold First Call (404 Model Resolve)** | `—` | **`3,255.5 ms`** *(one-time per process)* | Cached in `_RESOLVED_GEMINI_MODEL` thereafter |
| **Sequential Throughput** | **`215.6 sites/sec`** | **`0.45 sites/sec`** *(1 thread)* | Concurrency-limited by API RPM quota |
| **Local Digest Build Overhead** | `—` | **`0.013 ms`** avg (`0.005–0.054 ms`) | `< 0.001%` of total AI latency |
| **JSON + Pydantic Validation Overhead** | `—` | **`0.603 ms`** | `< 0.03%` of total AI latency |
| **Ground-Truth Field Accuracy (40 fields)** | **`72.5%` (`29/40`)** | **`95.0%` (`38/40`)** | **`+22.5%` absolute accuracy gain** |
| **Zero-Fabrication & Trap Handling** | `100%` (sparse, `© 2026`, Steve Jobs) | **`100%`** (sparse, `© 2026`, Steve Jobs) | Zero hallucinations observed |
| **Fallback Recovery Overhead (Mock Error)** | `—` | **`0.282 – 0.348 ms`** | Instantaneous local recovery |

**Where Live Gemini Outperformed Regex/DOM (`+9` extra fields recovered):**
- **Structured Physical Locality Extraction (`+7/8` sites):** Extracted `Andheri West`, `Bandra West`, `Koramangala`, `Baner`, `Saket`, `Madhapur`, `Indiranagar` directly into `physical_address` (regex extraction relies entirely on separate `location_verifier.py`).
- **Natural-Language Prose Founding Year:** Extracted `Founded 2016` from `"Started back in 2016"` (missed by `FOUNDED_RE`).
- **Natural-Language Leadership:** Extracted `Priya Nair` from `"our Managing Director Priya Nair leads 22 performance marketers"` (missed by regex name window).

### 5.3 Live Token Usage, Cost Estimate & Rate-Limit Stress Results

- **Measured Token Usage (`usageMetadata`, live `gemini-3-flash-preview` calls) `[Measured]`:**
  - Verification call (`1,739` prompt chars): `484` prompt + `203` output = **`687` total tokens** (`2,325.3 ms`)
  - Benchmark call (`1,786` prompt chars): `503` prompt + `216` output = **`719` total tokens** (`2,336.0 ms`)
  - **Measured Average:** **`493.5` prompt tokens + `209.5` output tokens = `703.0` total tokens / site**
  - *(Note: Real multi-page websites up to the 12,000-char digest cap will use roughly `~2,500–3,500` prompt tokens + `~200–300` output tokens per site `[Estimated]`.)*
- **Estimated API Cost per 1,000 Extracted Sites `[Estimated]`:**
  - On the current Free Tier key: **`$0.00`** (quota-capped).
  - On Paid Flash-tier pricing (`~$0.10–$0.50 / 1M` input tokens, `~$0.40–$3.00 / 1M` output tokens depending on Flash vs. Flash-Preview SKU):
    - Compact pages (~`494` in / `210` out): **`~$0.13 – $0.88` per 1,000 sites**
    - Full multi-page 12 KB digests (~`3,000` in / `250` out): **`~$0.40 – $2.25` per 1,000 sites**
- **Rate-Limit Burst Behavior (`Batch 2` immediately after `Batch 1`) `[Measured]`:**
  - Call #1 succeeded (`HTTP 200`, `2,336.0 ms`); Calls #2–#8 hit **`HTTP 429 Quota Exceeded`** (`776.1–892.9 ms` error RTT, `12.5%` API success during rapid back-to-back burst).
  - **Key Finding:** The current API key's Free Tier ceiling is **~8–10 requests/minute (RPM)**, whereas `orchestrator.py` launches **8–32 concurrent worker threads** without an AI rate limiter—causing immediate 429 bursts during large sweeps.
  - **Fallback Reliability `[Measured]`:** All **7/7** HTTP 429 failures silently fell back to deterministic Regex/DOM extraction with **0 crashes** and **100% contact preservation** for regex-extractable fields.

---

## 6. Automation Workflows Performance Audit `[Measured]`

### 6.1 CRM Export & Post-Scrape Auto-Sync (`app/services/crm_service.py`)

Benchmarked with **50 leads per payload** against an isolated in-process local HTTP mock receiver (`127.0.0.1`) across all 3 structured adapters (`webhook`, `hubspot`, `zoho`), plus simulated `HTTP 503 → 200` retry recovery and asynchronous `trigger_auto_crm_sync()`:

| Adapter | Exports Tested | Delivery Success Rate | Format Latency (Avg / p95) | Local HTTP Dispatch (Avg / p50) |
| :--- | :---: | :---: | :---: | :---: |
| **Universal Webhook** | 7 *(incl. 503 retry)* | **100.0%** | `0.018 ms` / `0.026 ms` | `77.54 ms`* / **`3.72 ms`** |
| **HubSpot Batch Companies** | 6 | **100.0%** | `0.442 ms` / `0.630 ms` | **`6.17 ms`** / **`3.92 ms`** |
| **Zoho CRM Batch Leads** | 6 | **100.0%** | `0.109 ms` / `0.123 ms` | **`3.81 ms`** / **`3.54 ms`** |
| **Combined Total** | **19** | **100.0% (`19/19`)** | **`0.181 ms`** / `0.566 ms` | `31.72 ms`* / **`3.73 ms`** |

*\*Average includes the intentional 503→200 retry backoff test (`521.11 ms` dispatch / `528.52 ms` total end-to-end).*

- **Retry Resilience (`HTTP 503 → 200`):** Recovered automatically on retry #1 in **`528.52 ms`** (`0.5s` backoff + 2 HTTP calls).
- **Non-Blocking Auto-Sync Spawn (`trigger_auto_crm_sync`):** Returned to caller in **`5.716 ms`** while asynchronously delivering to all 3 registered adapters (`webhook`, `hubspot`, `zoho`) in background daemon threads (`3/3 SUCCESS`).
- **Historical Audit (`crm_export_logs`):** `24` historical dispatches (`100%` success rate, `168` total leads exported).

### 6.2 Multi-Locality Sharded Campaign & Stage-by-Stage Latency Breakdown

Benchmarked in isolation across **4 Mumbai commercial shards** (`Andheri`, `Bandra`, `BKC`, `Lower Parel`, `5` candidate sites/shard with intentional cross-shard overlaps, deterministic extraction mode, zero external network noise):

- **Campaign Completion:** **`4/4` shards completed (`100%`)** in **`1.24 s`** (`1,237.93 ms` wall time; `254.2 – 298.9 ms` per shard).
- **Cross-Shard Deduplication:** `20` raw shard leads → **`17` unique verified leads** (**`15.0%` duplicate compression**, `17/17` phone-verified).

| Pipeline Stage | Invocations | Avg Latency `[Measured]` | p95 Latency `[Measured]` | Notes |
| :--- | :---: | :---: | :---: | :--- |
| **Stage 2: Query Generation** | 4 shards | `0.129 ms` | `0.173 ms` | Deterministic locality matrix |
| **Stage 3-4: Discovery** *(mocked)* | 4 shards | `0.043 ms` | `0.047 ms` | External Bing/Yahoo/DDG RTT `[Unavailable]` |
| **Stage 5: Single Crawl** *(mocked HTTP)* | 20 sites | `1.100 ms` | `1.741 ms` | Local BeautifulSoup parse only |
| **Stage 6A: Industry Classification** | 20 sites | `0.894 ms` | `1.230 ms` | Regex + exclusion rules |
| **Stage 6B: PIN Location Verification** | 20 sites | `1.356 ms` | `1.821 ms` | Contextual window + PIN/STD check |
| **Stage 7: Extraction (Regex Mode)** | 20 sites | `6.036 ms` | `8.324 ms` | With Live Gemini: **`~2,224 ms/site`** |
| **Stage 8-9: Validation & ICP Scoring** | 20 sites | `0.121 ms` | `0.196 ms` | 4-pillar 100-point rubric |
| **Stage 9: Dedupe & SQLite Persist** | 4 shards | `5.153 ms` | `6.084 ms` | Cross-city SQLite check + dedupe |
| **Stage 10: CSV Export (3 files/shard)** | 4 shards | `2.899 ms` | `4.191 ms` | Qualified + phone + discovery CSVs |
| **Total Per-Shard Orchestration** | 4 shards | **`252.93 ms`** | `274.27 ms` | Excludes live web/LLM network wait |

### 6.3 Historical Autonomous Run Audit (`research_runs`) `[Measured]`

Inspecting the persisted `research_runs` table (`227` pre-test / `248` post-test runs):
- `campaign_shard` (`completed`): `171` pre-test (`180` post-test) — **`95.0%` shard completion rate** (`9` stale `running` shards from earlier interrupted sessions).
- `api` (`completed`): `8` pre-test (`12` post-test) — **`100%` completion rate**.
- `campaign` (`queued`): `39` pre-test (`46` post-test) — **Status-update bug identified** (see Section 7).

---

## 7. Observed Bottlenecks, Reliability Risks & Prioritized Recommendations

| Priority | Finding `[Measured / Code-Verified]` | Impact | Recommended Fix |
| :---: | :--- | :--- | :--- |
| **P0** | **`reset_city_scrape_state()` wipes production DB on startup & tests** ([run.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/run.py#L112), [persistence.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/persistence.py#L1320), `tests/test_api.py`) | Restarting `run.py` calls `reset_city_scrape_state("")` which runs `DELETE FROM companies` & `DELETE FROM company_evidence`; running `test_api.py` deletes live city data. | Remove unconditional `reset_city_scrape_state("")` from `run.py` startup and isolate `tests/` with temporary SQLite DB fixtures. |
| **P0** | **Free-Tier Gemini RPM (`~8–10 RPM`) vs. `24–32` parallel workers** ([orchestrator.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/orchestrator.py#L377)) | Burst crawls immediately trigger HTTP 429s, adding `~850 ms` wasted error RTT per site before falling back to regex. | Add a token-bucket rate limiter / semaphore around `_extract_with_ai()`, or invoke Gemini **selectively** only when deterministic extraction misses phone/email/leadership (hybrid gate—saves ~60–80% of API calls and avoids 429 bursts). |
| **P1** | **Parent `campaign` rows remain stuck in `queued`** ([orchestrator.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/orchestrator.py#L662)) | `execute_multi_locality_campaign()` creates a parent row in `research_runs` (`queued`) but never marks it `running` or `completed` (`39` orphaned `queued` rows). | Call `update_research_run(campaign_id, execution_status="completed", completed_at=..., businesses_validated=...)` at campaign exit. |
| **P1** | **Mid-crawl 1-by-1 SQLite commits are 60× slower than batched writes** ([orchestrator.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/orchestrator.py#L349)) | `15.30 ms/row` streaming vs. `0.256 ms/row` batched creates lock contention under 24–32 threads. | Buffer leads and flush via `save_companies_batch()` every `5–10` leads or every `2s`. |
| **P2** | **Deep `str(soup)[:80000]` scan slows regex fallback (`1.25 ms → 6.91 ms`)** ([extraction.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/extraction.py#L728)) | Serializing the entire BeautifulSoup tree back to string on every phone-less page dominates CPU time in deterministic mode. | Keep raw `resp.text[:80000]` from `crawler.py` (or scan raw HTML before DOM destruction) instead of calling `str(soup)`. |
| **P2** | **`.env` still points to retired `gemini-2.0-flash`** | Causes one extra HTTP 404 round-trip (`+1.0s`) on the first extraction call after each process restart before auto-resolving to `gemini-3-flash-preview`. | When ready to update `.env`, set `GEMINI_MODEL=gemini-3-flash-preview` (or a paid GA Flash model). |

---

## 8. Explicitly Unavailable Metrics

To avoid assumptions or fabricated figures, the following parameters are marked **`[Unavailable]`** for this audit run:

| Metric | Reason Unavailable | How to Measure When Needed |
| :--- | :--- | :--- |
| **Supabase Cloud PostgreSQL Latency & Upsert Throughput** | `USE_SUPABASE=false` in `.env` (SQLite WAL active) | Set `USE_SUPABASE=true` with active credentials and benchmark `SUPABASE_CLIENT.upsert_companies()`. |
| **Live Public Search Engine (Bing/Yahoo/DDG) & Third-Party Website Crawl RTT** | Excluded from deterministic harness to avoid external anti-bot rate limits and non-reproducible network variance | Inspect `METRICS_COLLECTOR.snapshot()["pipeline_stages"]` (`discovery`, `crawl_single`) after a live city scrape. |
| **Paid-Tier Gemini Parallel Throughput Ceiling** | Current `.env` key is Free Tier (~8–10 RPM cap observed in Batch 2) | Re-run `.\.venv\Scripts\python scripts/run_performance_audit.py --only-live-ai` with a billed API key. |

---

*Reproducible Audit Harness:* [scripts/run_performance_audit.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/scripts/run_performance_audit.py) | *Non-Intrusive Telemetry Module:* [app/services/metrics_collector.py](file:///c:/Users/juned/OneDrive/Desktop/JS_Intern/geographical_scraping_system/app/services/metrics_collector.py)
