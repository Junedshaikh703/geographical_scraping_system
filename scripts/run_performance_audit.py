r"""Comprehensive, non-destructive performance & AI telemetry audit harness for Dakini AI.

Measures:
  1. Disk storage & SQLite WAL internal architecture (read-only on production DB)
  2. Process RAM lifecycle & component memory footprints (Windows ctypes + tracemalloc)
  3. CPU utilization, ThreadPool scaling (8/24/32 workers) & core pipeline microbenchmarks
  4. AI Extraction (Gemini Flash vs. Deterministic Regex/DOM) latency, tokens, accuracy & fallback
  5. Automation workflows (Multi-locality sharded campaign + CRM adapters against local mock server)

Usage:
    .\.venv\Scripts\python scripts/run_performance_audit.py [--live-ai] [--only-live-ai] [--output audit_results.json]
"""
from __future__ import annotations

import argparse
import ctypes
import gc
import http.server
import json
import os
import platform
import shutil
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

from bs4 import BeautifulSoup

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


# ---------------------------------------------------------------------------
# Windows Process RAM & CPU Helpers (Zero external dependencies)
# ---------------------------------------------------------------------------

class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


def get_process_memory_mb() -> dict[str, float]:
    """Return current and peak Working Set RAM (MB) via Windows psapi."""
    try:
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_bool
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        handle = kernel32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return {
                "working_set_mb": round(counters.WorkingSetSize / (1024 * 1024), 2),
                "peak_working_set_mb": round(counters.PeakWorkingSetSize / (1024 * 1024), 2),
                "private_mb": round(counters.PagefileUsage / (1024 * 1024), 2),
            }
    except Exception:
        pass
    return {"working_set_mb": 0.0, "peak_working_set_mb": 0.0, "private_mb": 0.0}


def get_process_cpu_seconds() -> float:
    """Return cumulative user + kernel CPU seconds consumed by this process."""
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.GetProcessTimes.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        kernel32.GetProcessTimes.restype = ctypes.c_bool
        creation, exit_t, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        handle = kernel32.GetCurrentProcess()
        if kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_t),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            k = (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
            u = (user.dwHighDateTime << 32) | user.dwLowDateTime
            return (k + u) / 10_000_000.0
    except Exception:
        pass
    return time.process_time()


# ---------------------------------------------------------------------------
# 1. Storage & Database Audit (Strictly Read-Only)
# ---------------------------------------------------------------------------

def audit_storage() -> dict[str, Any]:
    total_bytes = 0
    total_files = 0
    dir_stats: dict[str, dict[str, int]] = {}
    ext_stats: dict[str, dict[str, int]] = {}
    app_py_files = 0
    app_py_loc = 0

    for root, _dirs, files in os.walk(PROJECT_ROOT):
        rel_root = Path(root).relative_to(PROJECT_ROOT)
        top_bucket = rel_root.parts[0] if rel_root.parts else "<root>"
        b = dir_stats.setdefault(top_bucket, {"bytes": 0, "files": 0})

        for fname in files:
            fpath = Path(root) / fname
            try:
                sz = fpath.stat().st_size
            except OSError:
                continue
            total_bytes += sz
            total_files += 1
            b["bytes"] += sz
            b["files"] += 1

            ext = fpath.suffix.lower() or "<no_ext>"
            eb = ext_stats.setdefault(ext, {"bytes": 0, "files": 0})
            eb["bytes"] += sz
            eb["files"] += 1

            if top_bucket == "app" and ext == ".py":
                app_py_files += 1
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        app_py_loc += sum(1 for _ in f)
                except OSError:
                    pass

    directories = []
    for name, info in sorted(dir_stats.items(), key=lambda x: x[1]["bytes"], reverse=True):
        directories.append({
            "name": name,
            "bytes": info["bytes"],
            "mb": round(info["bytes"] / (1024 * 1024), 2),
            "share_pct": round((100.0 * info["bytes"] / total_bytes), 2) if total_bytes else 0.0,
            "files": info["files"],
        })

    key_exts = [".pyd", ".pyc", ".py", ".db", ".csv", ".dll", ".xlsx"]
    extensions = []
    other_bytes = 0
    other_files = 0
    for ext, info in ext_stats.items():
        if ext in key_exts:
            extensions.append({
                "ext": ext,
                "bytes": info["bytes"],
                "mb": round(info["bytes"] / (1024 * 1024), 2),
                "files": info["files"],
            })
        else:
            other_bytes += info["bytes"]
            other_files += info["files"]
    extensions.sort(key=lambda x: x["bytes"], reverse=True)
    extensions.append({
        "ext": "other",
        "bytes": other_bytes,
        "mb": round(other_bytes / (1024 * 1024), 2),
        "files": other_files,
    })

    return {
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "total_files": total_files,
        "app_python_modules": app_py_files,
        "app_python_loc": app_py_loc,
        "directories": directories,
        "extensions": extensions,
    }


def audit_database() -> dict[str, Any]:
    db_path = PROJECT_ROOT / "data" / "dakini_discovery.db"
    if not db_path.exists():
        return {"exists": False}

    size_bytes = db_path.stat().st_size
    wal_path = Path(str(db_path) + "-wal")
    shm_path = Path(str(db_path) + "-shm")
    wal_bytes = wal_path.stat().st_size if wal_path.exists() else 0
    shm_bytes = shm_path.stat().st_size if shm_path.exists() else 0

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        page_count = conn.execute("PRAGMA page_count").fetchone()[0]
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        freelist_count = conn.execute("PRAGMA freelist_count").fetchone()[0]
        cache_size = conn.execute("PRAGMA cache_size").fetchone()[0]

        table_names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        tables: list[dict[str, Any]] = []
        est_payload_total = 0
        for t in table_names:
            row_count = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            cols = [c[1] for c in conn.execute(f"PRAGMA table_info({t})").fetchall()]
            if row_count > 0 and cols:
                sum_expr = " + ".join(f"COALESCE(LENGTH(CAST(\"{c}\" AS BLOB)), 0)" for c in cols)
                payload_bytes = conn.execute(f"SELECT COALESCE(SUM({sum_expr}), 0) FROM {t}").fetchone()[0]
            else:
                payload_bytes = 0
            est_payload_total += payload_bytes
            tables.append({
                "table": t,
                "rows": row_count,
                "payload_bytes": payload_bytes,
                "payload_kb": round(payload_bytes / 1024.0, 2),
                "payload_mb": round(payload_bytes / (1024 * 1024), 3),
                "avg_row_bytes": round(payload_bytes / row_count, 1) if row_count else 0.0,
            })

        tables.sort(key=lambda x: x["payload_bytes"], reverse=True)
        companies_count = next((t["rows"] for t in tables if t["table"] == "companies"), 0)
        evidence_count = next((t["rows"] for t in tables if t["table"] == "company_evidence"), 0)
        phone_leads = conn.execute("SELECT COUNT(*) FROM companies WHERE phone IS NOT NULL AND phone != ''").fetchone()[0]
        ai_evidence_rows = conn.execute(
            "SELECT COUNT(*) FROM company_evidence WHERE evidence_excerpt LIKE 'AI extracted%'"
        ).fetchone()[0]

        runs_breakdown = [
            {"trigger_type": r[0], "status": r[1], "count": r[2]}
            for r in conn.execute(
                "SELECT trigger_type, execution_status, COUNT(*) FROM research_runs GROUP BY trigger_type, execution_status ORDER BY COUNT(*) DESC"
            ).fetchall()
        ]
        crm_logs_breakdown = [
            {"crm_type": r[0], "status": r[1], "trigger_type": r[2], "count": r[3], "total_leads": r[4]}
            for r in conn.execute(
                "SELECT crm_type, status, trigger_type, COUNT(*), COALESCE(SUM(leads_count), 0) FROM crm_export_logs GROUP BY crm_type, status, trigger_type"
            ).fetchall()
        ]

        kb_per_lead = round((size_bytes / 1024.0) / companies_count, 2) if companies_count else 0.0
        used_bytes = (page_count - freelist_count) * page_size
        index_overhead_bytes = max(0, used_bytes - est_payload_total)

        return {
            "exists": True,
            "physical_bytes": size_bytes,
            "physical_mb": round(size_bytes / (1024 * 1024), 2),
            "wal_bytes": wal_bytes,
            "shm_bytes": shm_bytes,
            "journal_mode": journal_mode,
            "page_count": page_count,
            "page_size": page_size,
            "freelist_count": freelist_count,
            "freelist_kb": round((freelist_count * page_size) / 1024.0, 2),
            "cache_size_pragma": cache_size,
            "table_count": len(tables),
            "tables": tables,
            "estimated_payload_total_kb": round(est_payload_total / 1024.0, 2),
            "estimated_index_and_btree_overhead_kb": round(index_overhead_bytes / 1024.0, 2),
            "companies_count": companies_count,
            "phone_leads_count": phone_leads,
            "evidence_count": evidence_count,
            "avg_evidence_per_company": round(evidence_count / companies_count, 2) if companies_count else 0.0,
            "ai_evidence_rows_historical": ai_evidence_rows,
            "kb_per_verified_lead": kb_per_lead,
            "projected_100k_leads_mb": round((kb_per_lead * 100_000) / 1024.0, 1) if kb_per_lead else 0.0,
            "research_runs_breakdown": runs_breakdown,
            "crm_logs_breakdown": crm_logs_breakdown,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. Subprocess RAM Lifecycle Measurements (Clean Process Boundaries)
# ---------------------------------------------------------------------------

def _run_mem_probe(snippet: str) -> dict[str, Any]:
    cmd = [sys.executable, "-c", snippet]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    out = subprocess.check_output(cmd, cwd=str(PROJECT_ROOT), env=env, text=True, timeout=60)
    return json.loads(out.strip().splitlines()[-1])


def benchmark_ram_lifecycle() -> dict[str, Any]:
    helper_code = """
import ctypes, gc, json, tracemalloc, warnings
warnings.filterwarnings("ignore", category=UserWarning)
class PMC(ctypes.Structure):
    _fields_ = [("cb",ctypes.c_ulong),("PageFaultCount",ctypes.c_ulong),("PeakWorkingSetSize",ctypes.c_size_t),
                ("WorkingSetSize",ctypes.c_size_t),("a",ctypes.c_size_t),("b",ctypes.c_size_t),
                ("c",ctypes.c_size_t),("d",ctypes.c_size_t),("PagefileUsage",ctypes.c_size_t),("PeakPagefileUsage",ctypes.c_size_t)]
k32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi
k32.GetCurrentProcess.restype = ctypes.c_void_p
psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
psapi.GetProcessMemoryInfo.restype = ctypes.c_bool
def ws():
    p = PMC(); p.cb = ctypes.sizeof(PMC)
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(p), p.cb)
    return round(p.WorkingSetSize/(1024*1024), 2), round(p.PeakWorkingSetSize/(1024*1024), 2)
"""
    boot_probe = _run_mem_probe(helper_code + """
tracemalloc.start()
import sqlite3, requests, pydantic
from bs4 import BeautifulSoup
import fastapi
cur, peak = tracemalloc.get_traced_memory()
w, pw = ws()
print(json.dumps({"working_set_mb": w, "peak_ws_mb": pw, "traced_heap_mb": round(cur/(1024*1024), 2), "traced_peak_mb": round(peak/(1024*1024), 2)}))
""")

    idle_probe = _run_mem_probe(helper_code + """
tracemalloc.start()
import app.main
cur, peak = tracemalloc.get_traced_memory()
w, pw = ws()
print(json.dumps({"working_set_mb": w, "peak_ws_mb": pw, "traced_heap_mb": round(cur/(1024*1024), 2), "traced_peak_mb": round(peak/(1024*1024), 2)}))
""")

    crawl_probe = _run_mem_probe(helper_code + """
import os, time, tempfile
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
tracemalloc.start()
import app.main
from app.services.extraction import extract_business_data
from app.services.industry_classifier import classify_industry
from app.services.location_verifier import verify_location
from app.services.scoring import score_lead
from app.services.dedupe import IndexedDeduplicator

os.environ["GEMINI_API_KEY"] = ""
sample_html = "<html><head><title>Apex Digital Mumbai</title></head><body><h1>Apex Digital Marketing Agency</h1><p>SEO, Performance Marketing, PPC, Social Media Marketing in Andheri West, Mumbai 400053. Head office: 402 Lotus Park, Road 12, Andheri West, Mumbai 400053. Founded in 2018. 35 employees. CEO Rahul Verma.</p><a href='tel:+919876543210'>Call</a><a href='mailto:hello@apexdigital.in'>Email</a>" + ("<p>Digital marketing case study content for Indian enterprise clients. </p>" * 80) + "</body></html>"

def worker_task(i):
    soup = BeautifulSoup(sample_html, "html.parser")
    text = soup.get_text(" ", strip=True)
    pages = [{"url": f"https://agency{i}.in/contact", "page_type": "contact", "title": f"Agency {i} Digital Marketing", "text": text, "soup": soup}]
    classify_industry(f"Agency {i}", text, [f"Agency {i} Digital Marketing"], "Digital Marketing")
    verify_location("Mumbai", "Maharashtra", "India", "Andheri", pages)
    biz = extract_business_data(f"https://agency{i}.in", pages, city="Mumbai", state="Maharashtra")
    score_lead(biz, "Digital Marketing")
    return biz

results = {}
for workers in (8, 24, 32):
    deduper = IndexedDeduplicator()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(worker_task, i) for i in range(workers * 8)]
        for f in futs:
            deduper.add_or_merge(f.result())
    cur, peak = tracemalloc.get_traced_memory()
    w, pw = ws()
    results[f"workers_{workers}"] = {"working_set_mb": w, "peak_ws_mb": pw, "traced_heap_mb": round(cur/(1024*1024), 2)}
    del deduper, futs

gc.collect()
cur, peak = tracemalloc.get_traced_memory()
w, pw = ws()
results["post_gc"] = {"working_set_mb": w, "peak_ws_mb": pw, "traced_heap_mb": round(cur/(1024*1024), 2)}
print(json.dumps(results))
""")

    return {
        "boot_and_imports": boot_probe,
        "server_idle": idle_probe,
        "active_concurrency": crawl_probe,
    }


# ---------------------------------------------------------------------------
# 3. Core Pipeline & Component Microbenchmarks
# ---------------------------------------------------------------------------

SAMPLE_HTML_TEMPLATE = """<!doctype html>
<html>
<head>
  <title>{name} | Digital Marketing & SEO Agency in {city}</title>
  <meta name="description" content="{name} is a full-service digital marketing, SEO, and performance marketing agency in {locality}, {city}." />
  <script type="application/ld+json">
  {{"@context":"https://schema.org","@type":"Organization","name":"{name}","telephone":"+91{phone}"}}
  </script>
</head>
<body>
  <header><h1>{name}</h1></header>
  <main>
    <section>
      <h2>Services</h2>
      <p>We specialize in search engine optimization, performance marketing, PPC management, social media marketing, and lead generation.</p>
      <p>Founded in {year}, our team of {team_size} employees serves B2B brands across India.</p>
      <p>Leadership: {ceo} is our Founder and CEO.</p>
    </section>
    <section id="contact">
      <h2>Head Office</h2>
      <p>Corporate Office: 5th Floor, {locality} Business Tower, {city} - {pin}, India.</p>
      <a href="tel:+91{phone}">+91 {phone}</a>
      <a href="mailto:{email}">{email}</a>
    </section>
  </main>
  <footer>© 2026 {name}. All rights reserved.</footer>
</body>
</html>"""


def benchmark_core_microbenchmarks() -> dict[str, Any]:
    from app.services.dedupe import IndexedDeduplicator
    from app.services.extraction import extract_business_data, _extract_with_ai, ExtractedBusinessProfile
    from app.services.industry_classifier import classify_industry
    from app.services.location_verifier import verify_location
    from app.services.persistence import init_db, save_companies_batch
    from app.services.scoring import score_lead
    from app.services.validation import validate_lead

    # Ensure AI disabled during deterministic microbenchmarks
    old_key = os.environ.get("GEMINI_API_KEY")
    os.environ["GEMINI_API_KEY"] = ""
    try:
        # A. Deduplication benchmark (4,233 records for direct apples-to-apples comparison + memory)
        dedupe_records = [
            {
                "company_name": f"Growth Agency {i % 3800} Pvt Ltd",
                "website": f"https://growthagency{i % 3800}.in",
                "phone": f"+9198{10000000 + (i % 3800):08d}",
                "email": f"contact@growthagency{i % 3800}.in",
                "city": ["Mumbai", "Bengaluru", "Delhi", "Pune", "Hyderabad"][i % 5],
                "lead_quality_score": 70 + (i % 30),
                "source": "Public Web Discovery",
            }
            for i in range(4233)
        ]

        gc.collect()
        tracemalloc.start()
        t0 = time.perf_counter()
        deduper = IndexedDeduplicator()
        for rec in dedupe_records:
            deduper.add_or_merge(rec)
        dedupe_ms = (time.perf_counter() - t0) * 1000.0
        dedupe_cur, dedupe_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        unique_cnt = len(deduper.get_results())

        # B. Prepare 100 realistic HTML pages
        html_pages = []
        for i in range(100):
            city = ["Mumbai", "Bengaluru", "Delhi", "Pune", "Hyderabad"][i % 5]
            loc = ["Andheri West", "Koramangala", "Saket", "Baner", "Madhapur"][i % 5]
            pin = ["400053", "560034", "110017", "411045", "500081"][i % 5]
            html = SAMPLE_HTML_TEMPLATE.format(
                name=f"Apex Digital {i} Pvt Ltd",
                city=city,
                locality=loc,
                pin=pin,
                phone=f"98765{i:05d}",
                email=f"hello@apexdigital{i}.in",
                year=2015 + (i % 9),
                team_size=15 + (i % 50),
                ceo=f"Rohan Sharma",
            )
            html_pages.append((i, city, loc, html))

        # Per-page HTML parse memory measurement
        gc.collect()
        tracemalloc.start()
        s_tmp = BeautifulSoup(html_pages[0][3], "html.parser")
        parse_mem_cur, parse_mem_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        del s_tmp

        # Pre-parse pages + measure HTML parse + Regex/DOM extraction (100 pages)
        parsed_bundle = []
        t_parse0 = time.perf_counter()
        for i, city, loc, html in html_pages:
            soup = BeautifulSoup(html, "html.parser")
            txt = soup.get_text(" ", strip=True)
            title = soup.title.get_text(strip=True) if soup.title else ""
            parsed_bundle.append((i, city, loc, title, txt, soup))
        parse_only_ms = (time.perf_counter() - t_parse0) * 1000.0

        # Extraction benchmark (Regex/DOM)
        extracted_leads = []
        cpu0 = get_process_cpu_seconds()
        t_ext0 = time.perf_counter()
        for i, city, loc, title, txt, soup in parsed_bundle:
            pages = [{"url": f"https://apexdigital{i}.in/contact", "page_type": "contact", "title": title, "text": txt, "soup": soup}]
            biz = extract_business_data(f"https://apexdigital{i}.in", pages, city=city, locality=loc)
            extracted_leads.append((city, loc, title, txt, pages, biz))
        ext_ms = (time.perf_counter() - t_ext0) * 1000.0
        ext_cpu_s = get_process_cpu_seconds() - cpu0

        # Combined HTML parse + extraction (apples-to-apples with baseline "100 full HTML pages")
        t_full0 = time.perf_counter()
        for i, city, loc, html in html_pages:
            soup = BeautifulSoup(html, "html.parser")
            txt = soup.get_text(" ", strip=True)
            title = soup.title.get_text(strip=True) if soup.title else ""
            pages = [{"url": f"https://apexdigital{i}.in/contact", "page_type": "contact", "title": title, "text": txt, "soup": soup}]
            extract_business_data(f"https://apexdigital{i}.in", pages, city=city, locality=loc)
        full_parse_and_ext_ms = (time.perf_counter() - t_full0) * 1000.0

        # Industry Classification benchmark
        t_cls0 = time.perf_counter()
        for city, loc, title, txt, pages, biz in extracted_leads:
            classify_industry(biz["company_name"], txt, [title], "Digital Marketing")
        cls_ms = (time.perf_counter() - t_cls0) * 1000.0

        # Location Verification benchmark (PIN-grounded)
        t_loc0 = time.perf_counter()
        for city, loc, title, txt, pages, biz in extracted_leads:
            verify_location(city, "", "India", loc, pages)
        loc_ms = (time.perf_counter() - t_loc0) * 1000.0

        # Validation + 4-Pillar 100-Point ICP Scoring benchmark
        t_sc0 = time.perf_counter()
        scored_leads = []
        for city, loc, title, txt, pages, biz in extracted_leads:
            biz["location_type"] = "headquarters"
            biz["industry_subcategory"] = "SEO Agencies"
            biz["services"] = ["search engine optimization", "performance marketing"]
            v = validate_lead(biz)
            sc, reason = score_lead(v, target_category="Digital Marketing")
            v["lead_quality_score"] = sc
            v["score_reason"] = reason
            scored_leads.append(v)
        sc_ms = (time.perf_counter() - t_sc0) * 1000.0

        # SQLite WAL Batch Commit benchmark (isolated temp DB)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "bench_wal.db")
            init_db(tmp_db)
            t_db0 = time.perf_counter()
            save_companies_batch(scored_leads, db_path=tmp_db)
            db_batch_ms = (time.perf_counter() - t_db0) * 1000.0

            # Also measure single-record streaming commits (as done mid-crawl in orchestrator.py)
            t_stream0 = time.perf_counter()
            for lead in scored_leads[:25]:
                save_companies_batch([lead], db_path=tmp_db)
            db_stream_ms = (time.perf_counter() - t_stream0) * 1000.0

        # ThreadPoolExecutor throughput at 8, 24, 32 workers
        pool_results = {}
        for workers in (8, 24, 32):
            n_tasks = 2000
            t_p0 = time.perf_counter()
            with ThreadPoolExecutor(max_workers=workers) as ex:
                list(ex.map(lambda x: x * x, range(n_tasks)))
            p_ms = (time.perf_counter() - t_p0) * 1000.0
            pool_results[f"workers_{workers}"] = {
                "tasks": n_tasks,
                "duration_ms": round(p_ms, 2),
                "tasks_per_sec": round(n_tasks / (p_ms / 1000.0), 1),
            }

        # Simulated I/O-bound 24-worker crawl CPU utilization benchmark
        logical_cpus = os.cpu_count() or 1
        cpu_io0 = get_process_cpu_seconds()
        wall_io0 = time.perf_counter()

        def _io_task(idx: int) -> None:
            time.sleep(0.08)  # Simulated HTTP socket wait
            soup = BeautifulSoup(html_pages[idx % 100][3], "html.parser")
            txt = soup.get_text(" ", strip=True)
            pages = [{"url": f"https://sim{idx}.in/contact", "page_type": "contact", "title": "Sim Agency", "text": txt, "soup": soup}]
            extract_business_data(f"https://sim{idx}.in", pages, city="Mumbai")

        with ThreadPoolExecutor(max_workers=24) as ex:
            list(ex.map(_io_task, range(96)))
        wall_io_s = time.perf_counter() - wall_io0
        cpu_io_s = get_process_cpu_seconds() - cpu_io0
        active_crawl_cpu_pct = round(100.0 * (cpu_io_s / (wall_io_s * logical_cpus)), 2)

        return {
            "logical_cpus": logical_cpus,
            "deduplication": {
                "records_processed": len(dedupe_records),
                "unique_entities": unique_cnt,
                "duration_ms": round(dedupe_ms, 2),
                "ops_per_sec": round(len(dedupe_records) / (dedupe_ms / 1000.0), 1),
                "ms_per_record": round(dedupe_ms / len(dedupe_records), 4),
                "traced_ram_kb": round(dedupe_cur / 1024.0, 2),
                "kb_per_unique_entity": round((dedupe_cur / 1024.0) / max(1, unique_cnt), 3),
            },
            "html_parse_only_100": {
                "duration_ms": round(parse_only_ms, 2),
                "ms_per_page": round(parse_only_ms / 100.0, 3),
                "pages_per_sec": round(100.0 / (parse_only_ms / 1000.0), 1),
                "per_page_buffer_kb": round(parse_mem_peak / 1024.0, 2),
            },
            "regex_extraction_only_100": {
                "duration_ms": round(ext_ms, 2),
                "ms_per_page": round(ext_ms / 100.0, 3),
                "pages_per_sec": round(100.0 / (ext_ms / 1000.0), 1),
                "cpu_seconds": round(ext_cpu_s, 4),
            },
            "parse_plus_regex_extraction_100": {
                "duration_ms": round(full_parse_and_ext_ms, 2),
                "ms_per_page": round(full_parse_and_ext_ms / 100.0, 3),
                "pages_per_sec": round(100.0 / (full_parse_and_ext_ms / 1000.0), 1),
            },
            "industry_classification_100": {
                "duration_ms": round(cls_ms, 2),
                "ms_per_site": round(cls_ms / 100.0, 3),
                "sites_per_sec": round(100.0 / (cls_ms / 1000.0), 1),
            },
            "location_verification_100": {
                "duration_ms": round(loc_ms, 2),
                "ms_per_site": round(loc_ms / 100.0, 3),
                "sites_per_sec": round(100.0 / (loc_ms / 1000.0), 1),
            },
            "validation_and_icp_scoring_100": {
                "duration_ms": round(sc_ms, 2),
                "ms_per_lead": round(sc_ms / 100.0, 3),
                "leads_per_sec": round(100.0 / (sc_ms / 1000.0), 1),
            },
            "sqlite_wal_commits": {
                "batch_100_ms": round(db_batch_ms, 2),
                "batch_ms_per_company": round(db_batch_ms / 100.0, 3),
                "batch_companies_per_sec": round(100.0 / (db_batch_ms / 1000.0), 1),
                "streaming_single_25_ms": round(db_stream_ms, 2),
                "streaming_ms_per_company": round(db_stream_ms / 25.0, 3),
                "streaming_companies_per_sec": round(25.0 / (db_stream_ms / 1000.0), 1),
            },
            "thread_pool_scaling": pool_results,
            "simulated_io_crawl_24_workers": {
                "sites": 96,
                "wall_seconds": round(wall_io_s, 3),
                "cpu_seconds": round(cpu_io_s, 3),
                "avg_system_cpu_pct": active_crawl_cpu_pct,
            },
        }
    finally:
        if old_key is not None:
            os.environ["GEMINI_API_KEY"] = old_key
        else:
            os.environ.pop("GEMINI_API_KEY", None)


# ---------------------------------------------------------------------------
# 4. AI Extraction Benchmark (Live Gemini vs. Deterministic Regex/DOM)
# ---------------------------------------------------------------------------

AI_EVAL_CORPUS = [
    {
        "id": "standard_full",
        "url": "https://apexdigital-mumbai.in",
        "city": "Mumbai",
        "state": "Maharashtra",
        "pages": [
            {
                "url": "https://apexdigital-mumbai.in/contact",
                "page_type": "contact",
                "title": "Apex Digital Pvt Ltd | Contact",
                "text": "Apex Digital Pvt Ltd is a performance marketing and SEO agency established in 2018. Head Office: 402 Lotus Corporate Park, Andheri West, Mumbai 400053. Team of 35 specialists. Founder & CEO: Rahul Verma. Call +91 98201 44556 or email hello@apexdigital-mumbai.in. Copyright 2026.",
                "soup": None,
            }
        ],
        "expected": {
            "phone": "+919820144556",
            "email": "hello@apexdigital-mumbai.in",
            "contact_person": "Rahul Verma",
            "company_age": "Founded 2018",
            "locality": "Andheri West",
        },
    },
    {
        "id": "obfuscated_email_whatsapp",
        "url": "https://growthpulse-media.in",
        "city": "Mumbai",
        "state": "Maharashtra",
        "pages": [
            {
                "url": "https://growthpulse-media.in/contact",
                "page_type": "contact",
                "title": "GrowthPulse Media",
                "text": "Reach GrowthPulse Media at connect [at] growthpulse-media [dot] in or chat on WhatsApp https://wa.me/919876512345. Located in Bandra West, Mumbai 400050. Since 2019, our Managing Director Priya Nair leads 22 performance marketers.",
                "soup": None,
            }
        ],
        "expected": {
            "phone": "+919876512345",
            "email": "connect@growthpulse-media.in",
            "contact_person": "Priya Nair",
            "company_age": "Founded 2019",
            "locality": "Bandra West",
        },
    },
    {
        "id": "copyright_trap_no_founding_year",
        "url": "https://pixelcraft-studio.in",
        "city": "Bengaluru",
        "state": "Karnataka",
        "pages": [
            {
                "url": "https://pixelcraft-studio.in/about",
                "page_type": "about",
                "title": "PixelCraft Studio Bengaluru",
                "text": "PixelCraft Studio is a creative and branding agency in Koramangala, Bengaluru 560034. Reach us at sales@pixelcraft-studio.in or +91 99001 77889. Co-Founder: Arjun Menon. © 2026 PixelCraft Studio. All rights reserved.",
                "soup": None,
            }
        ],
        "expected": {
            "phone": "+919900177889",
            "email": "sales@pixelcraft-studio.in",
            "contact_person": "Arjun Menon",
            "company_age": "unknown",
            "locality": "Koramangala",
        },
    },
    {
        "id": "inspiration_quote_trap",
        "url": "https://novaspark-digital.in",
        "city": "Pune",
        "state": "Maharashtra",
        "pages": [
            {
                "url": "https://novaspark-digital.in/about",
                "page_type": "about",
                "title": "NovaSpark Digital",
                "text": "Our founder was deeply inspired by Steve Jobs and Elon Musk to craft bold digital campaigns. Today our CEO Vikram Deshmukh leads NovaSpark Digital in Baner, Pune 411045. Founded in 2017. Contact: team [at] novaspark-digital [dot] in | Mobile: 9823011223.",
                "soup": None,
            }
        ],
        "expected": {
            "phone": "+919823011223",
            "email": "team@novaspark-digital.in",
            "contact_person": "Vikram Deshmukh",
            "company_age": "Founded 2017",
            "locality": "Baner",
        },
    },
    {
        "id": "prose_leadership_and_team_size",
        "url": "https://veloxgrowth.in",
        "city": "Delhi",
        "state": "Delhi",
        "pages": [
            {
                "url": "https://veloxgrowth.in/who-we-are",
                "page_type": "about",
                "title": "Velox Growth Partners",
                "text": "Started back in 2016 in Saket, New Delhi 110017, Velox Growth Partners is steered at the helm by Ananya Kapoor (Co-Founder & Managing Director) alongside a tight-knit crew of forty growth strategists. Write to info@veloxgrowth.in or dial 011-41234567.",
                "soup": None,
            }
        ],
        "expected": {
            "phone": "+911141234567",
            "email": "info@veloxgrowth.in",
            "contact_person": "Ananya Kapoor",
            "company_age": "Founded 2016",
            "locality": "Saket",
        },
    },
    {
        "id": "sparse_zero_fabrication",
        "url": "https://quietbrand-labs.in",
        "city": "Hyderabad",
        "state": "Telangana",
        "pages": [
            {
                "url": "https://quietbrand-labs.in",
                "page_type": "homepage",
                "title": "QuietBrand Labs",
                "text": "QuietBrand Labs builds brand identities and SEO roadmaps in Madhapur, Hyderabad 500081. Email hello@quietbrand-labs.in for proposals.",
                "soup": None,
            }
        ],
        "expected": {
            "phone": "",
            "email": "hello@quietbrand-labs.in",
            "contact_person": "",
            "company_age": "unknown",
            "locality": "Madhapur",
        },
    },
    {
        "id": "std_landline_and_links",
        "url": "https://meridian-adworks.in",
        "city": "Mumbai",
        "state": "Maharashtra",
        "pages": [
            {
                "url": "https://meridian-adworks.in/contact",
                "page_type": "contact",
                "title": "Meridian Adworks",
                "text": "Meridian Adworks — Full-service creative and paid media agency at Lower Parel, Mumbai 400013. Established 2014. 60+ professionals. Principal Director: Siddharth Joshi.",
                "soup": BeautifulSoup(
                    "<html><body><a href='tel:+912224987654'>Call Office</a><a href='mailto:biz@meridian-adworks.in'>Mail</a></body></html>",
                    "html.parser",
                ),
            }
        ],
        "expected": {
            "phone": "+912224987654",
            "email": "biz@meridian-adworks.in",
            "contact_person": "Siddharth Joshi",
            "company_age": "Founded 2014",
            "locality": "Lower Parel",
        },
    },
    {
        "id": "tollfree_and_performance",
        "url": "https://scaleup-click.in",
        "city": "Bengaluru",
        "state": "Karnataka",
        "pages": [
            {
                "url": "https://scaleup-click.in/contact",
                "page_type": "contact",
                "title": "ScaleUp Click Digital",
                "text": "ScaleUp Click Digital (Indiranagar, Bengaluru 560038). Toll-free helpline: 1800-266-4820. Email: growth@scaleup-click.in. Founded 2020 by CEO Karthik Rao. Team of 28 digital marketing specialists.",
                "soup": None,
            }
        ],
        "expected": {
            "phone": "+9118002664820",
            "email": "growth@scaleup-click.in",
            "contact_person": "Karthik Rao",
            "company_age": "Founded 2020",
            "locality": "Indiranagar",
        },
    },
]


def _score_extraction_accuracy(extracted: dict[str, Any], expected: dict[str, str]) -> dict[str, Any]:
    matches = {}
    for field, exp_val in expected.items():
        actual = str(extracted.get(field) or "").strip()
        if field == "company_age" and exp_val == "unknown":
            ok = actual.lower() in ("", "unknown")
        elif exp_val == "":
            ok = actual == ""
        elif field == "contact_person":
            ok = exp_val.lower() in actual.lower()
        elif field == "locality":
            ok = exp_val.lower() in actual.lower()
        else:
            ok = actual.lower() == exp_val.lower()
        matches[field] = {"ok": ok, "expected": exp_val, "actual": actual}
    return matches


def benchmark_ai_vs_regex(live_ai: bool = False) -> dict[str, Any]:
    from app.services.extraction import (
        _FAILED_GEMINI_KEYS,
        _RESOLVED_GEMINI_MODEL,
        extract_business_data,
    )
    from app.services.metrics_collector import METRICS_COLLECTOR

    # 1. Deterministic Regex/DOM baseline on the exact same 8-site corpus
    old_key = os.environ.get("GEMINI_API_KEY")
    os.environ["GEMINI_API_KEY"] = ""
    METRICS_COLLECTOR.reset()
    regex_latencies_ms = []
    regex_field_hits = 0
    regex_field_total = 0
    regex_per_case = []

    for case in AI_EVAL_CORPUS:
        t0 = time.perf_counter()
        res = extract_business_data(
            case["url"], case["pages"], city=case["city"], state=case["state"]
        )
        ms = (time.perf_counter() - t0) * 1000.0
        regex_latencies_ms.append(ms)
        acc = _score_extraction_accuracy(res, case["expected"])
        hits = sum(1 for v in acc.values() if v["ok"])
        regex_field_hits += hits
        regex_field_total += len(acc)
        regex_per_case.append({"id": case["id"], "ms": round(ms, 3), "hits": hits, "total": len(acc), "fields": acc})

    if old_key is not None:
        os.environ["GEMINI_API_KEY"] = old_key
    else:
        os.environ.pop("GEMINI_API_KEY", None)

    regex_summary = {
        "sites": len(AI_EVAL_CORPUS),
        "avg_ms": round(sum(regex_latencies_ms) / len(regex_latencies_ms), 3),
        "total_ms": round(sum(regex_latencies_ms), 3),
        "sites_per_sec": round(len(AI_EVAL_CORPUS) / (sum(regex_latencies_ms) / 1000.0), 1),
        "field_hits": regex_field_hits,
        "field_total": regex_field_total,
        "field_accuracy_pct": round(100.0 * regex_field_hits / regex_field_total, 2),
        "per_case": regex_per_case,
    }

    # 2. Failure fallback resilience check (simulated API timeout -> fallback to regex)
    METRICS_COLLECTOR.reset()
    _FAILED_GEMINI_KEYS.clear()
    with patch.dict(os.environ, {"GEMINI_API_KEY": "test-api-key"}):
        with patch("app.services.extraction.requests.post", side_effect=RuntimeError("Simulated timeout")):
            t_fb0 = time.perf_counter()
            fb_res = extract_business_data(
                AI_EVAL_CORPUS[0]["url"],
                AI_EVAL_CORPUS[0]["pages"],
                city=AI_EVAL_CORPUS[0]["city"],
                state=AI_EVAL_CORPUS[0]["state"],
            )
            fb_ms = (time.perf_counter() - t_fb0) * 1000.0
    fallback_test = {
        "recovered_phone": fb_res.get("phone") == AI_EVAL_CORPUS[0]["expected"]["phone"],
        "recovered_email": fb_res.get("email") == AI_EVAL_CORPUS[0]["expected"]["email"],
        "fallback_overhead_ms": round(fb_ms, 3),
        "status_recorded": METRICS_COLLECTOR.snapshot()["ai_extraction"]["status_breakdown"],
    }

    # 3. Live Gemini AI extraction on the exact same 8-site corpus
    live_summary: dict[str, Any] = {"executed": False, "reason": "--live-ai flag not set"}
    if live_ai:
        METRICS_COLLECTOR.reset()
        _FAILED_GEMINI_KEYS.clear()
        _RESOLVED_GEMINI_MODEL.clear()

        # Warmup 1 call to resolve retired gemini-2.0-flash -> active model (measured separately!)
        t_warm0 = time.perf_counter()
        _ = extract_business_data(
            AI_EVAL_CORPUS[0]["url"],
            AI_EVAL_CORPUS[0]["pages"],
            city=AI_EVAL_CORPUS[0]["city"],
            state=AI_EVAL_CORPUS[0]["state"],
        )
        warmup_ms = (time.perf_counter() - t_warm0) * 1000.0
        resolved_model_map = dict(_RESOLVED_GEMINI_MODEL)

        # Reset collector so steady-state 8-site batch reflects clean cached-model measurements
        METRICS_COLLECTOR.reset()
        ai_latencies_ms = []
        ai_field_hits = 0
        ai_field_total = 0
        ai_per_case = []

        for case in AI_EVAL_CORPUS:
            t0 = time.perf_counter()
            res = extract_business_data(
                case["url"], case["pages"], city=case["city"], state=case["state"]
            )
            ms = (time.perf_counter() - t0) * 1000.0
            ai_latencies_ms.append(ms)
            acc = _score_extraction_accuracy(res, case["expected"])
            hits = sum(1 for v in acc.values() if v["ok"])
            ai_field_hits += hits
            ai_field_total += len(acc)
            ai_per_case.append({"id": case["id"], "ms": round(ms, 2), "hits": hits, "total": len(acc), "fields": acc})

        snap = METRICS_COLLECTOR.snapshot()
        live_summary = {
            "executed": True,
            "warmup_model_resolution_ms": round(warmup_ms, 2),
            "resolved_model_map": resolved_model_map,
            "sites": len(AI_EVAL_CORPUS),
            "avg_e2e_extraction_ms": round(sum(ai_latencies_ms) / len(ai_latencies_ms), 2),
            "total_e2e_extraction_ms": round(sum(ai_latencies_ms), 2),
            "sites_per_sec_sequential": round(len(AI_EVAL_CORPUS) / (sum(ai_latencies_ms) / 1000.0), 3),
            "field_hits": ai_field_hits,
            "field_total": ai_field_total,
            "field_accuracy_pct": round(100.0 * ai_field_hits / ai_field_total, 2),
            "telemetry": snap["ai_extraction"],
            "attribution": snap["extraction_attribution"],
            "per_case": ai_per_case,
        }

    return {
        "regex_deterministic": regex_summary,
        "fallback_resilience": fallback_test,
        "live_gemini": live_summary,
    }


# ---------------------------------------------------------------------------
# 5. Automation Benchmarks (Local Mock CRM + Isolated Multi-Locality Campaign)
# ---------------------------------------------------------------------------

class _MockCRMHandler(http.server.BaseHTTPRequestHandler):
    fail_first_key = False
    fail_counter = 0

    def log_message(self, format: str, *args: Any) -> None:
        return  # Silence HTTP server logs

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        if self.path == "/retry-test" and _MockCRMHandler.fail_counter == 0:
            _MockCRMHandler.fail_counter += 1
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b'{"error":"temporary_unavailable"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status":"accepted"}')


def benchmark_crm_automation() -> dict[str, Any]:
    from app.services.crm_service import (
        export_leads_to_destination,
        trigger_auto_crm_sync,
    )
    from app.services.metrics_collector import METRICS_COLLECTOR
    from app.services.persistence import init_db, save_crm_destination

    METRICS_COLLECTOR.reset()
    _MockCRMHandler.fail_counter = 0

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _MockCRMHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    sample_leads = [
        {
            "company_name": f"Agency {i} Pvt Ltd",
            "website": f"https://agency{i}.in",
            "phone": f"+9198200{i:05d}",
            "email": f"contact@agency{i}.in",
            "city": "Mumbai",
            "state": "Maharashtra",
            "country": "India",
            "industry_category": "Digital Marketing",
            "industry_subcategory": "SEO Agencies",
            "contact_person": "Rahul Verma",
            "services": ["SEO", "PPC"],
        }
        for i in range(50)
    ]

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "crm_bench.db")
            init_db(tmp_db)

            for adapter in ("webhook", "hubspot", "zoho"):
                dest = save_crm_destination(
                    destination_id=f"bench_{adapter}",
                    customer_name=f"Bench {adapter}",
                    crm_type=adapter,
                    target_url=f"http://127.0.0.1:{port}/{adapter}",
                    api_key="demo-token",
                    city_filter="Mumbai",
                    auto_sync=True,
                    is_active=True,
                    db_path=tmp_db,
                )
                for _ in range(5):
                    export_leads_to_destination(
                        destination=dest,
                        city="Mumbai",
                        leads=sample_leads,
                        trigger_type="benchmark",
                        db_path=tmp_db,
                    )

            # Retry resilience test (503 -> 200)
            retry_dest = save_crm_destination(
                destination_id="bench_retry",
                customer_name="Retry Test",
                crm_type="webhook",
                target_url=f"http://127.0.0.1:{port}/retry-test",
                city_filter="Delhi",
                auto_sync=False,
                is_active=True,
                db_path=tmp_db,
            )
            t_r0 = time.perf_counter()
            retry_res = export_leads_to_destination(
                destination=retry_dest,
                city="Delhi",
                leads=sample_leads[:10],
                trigger_type="benchmark_retry",
                db_path=tmp_db,
            )
            retry_ms = (time.perf_counter() - t_r0) * 1000.0

            # Auto-sync non-blocking dispatch overhead
            t_auto0 = time.perf_counter()
            trigger_auto_crm_sync(city="Mumbai", leads=sample_leads[:10], run_id="bench_run", db_path=tmp_db)
            auto_spawn_ms = (time.perf_counter() - t_auto0) * 1000.0
            time.sleep(0.25)

            snap = METRICS_COLLECTOR.snapshot()["crm_automation"]
            return {
                "leads_per_payload": len(sample_leads),
                "summary": snap,
                "retry_503_to_200": {
                    "success": retry_res.get("success", False),
                    "status_code": retry_res.get("status_code"),
                    "total_duration_ms": round(retry_ms, 2),
                },
                "auto_sync_non_blocking_spawn_ms": round(auto_spawn_ms, 3),
            }
    finally:
        server.shutdown()
        server.server_close()


def benchmark_campaign_pipeline() -> dict[str, Any]:
    """Run an isolated 4-shard multi-locality campaign on temp DB/exports to measure stage breakdown."""
    from app.services.metrics_collector import METRICS_COLLECTOR
    from app.services.orchestrator import execute_multi_locality_campaign
    from app.services.persistence import init_db

    METRICS_COLLECTOR.reset()
    old_key = os.environ.get("GEMINI_API_KEY")
    os.environ["GEMINI_API_KEY"] = ""

    # 16 realistic mock sites across 4 shards (using example.* so orchestrator never overwrites production DB)
    shard_map = {
        "Andheri": [f"https://example.andheri-{i}.in" for i in range(5)],
        "Bandra": [f"https://example.bandra-{i}.in" for i in range(4)] + ["https://example.andheri-0.in"],
        "BKC": [f"https://example.bkc-{i}.in" for i in range(4)] + ["https://example.bandra-0.in"],
        "Lower Parel": [f"https://example.parel-{i}.in" for i in range(4)] + ["https://example.bkc-0.in"],
    }

    def _fake_discovery(self, queries, **kwargs):
        q_joined = " ".join(q.get("query", "") for q in queries)
        chosen_loc = "Andheri"
        for loc in shard_map:
            if loc.lower() in q_joined.lower():
                chosen_loc = loc
                break
        return [
            {"url": u, "domain": u.replace("https://", ""), "query": f"Digital Marketing {chosen_loc} Mumbai", "method": "mock_bench", "title": f"{chosen_loc} Agency"}
            for u in shard_map[chosen_loc]
        ]

    def _fake_crawl(url: str, max_pages: int = 3):
        idx_num = abs(hash(url)) % 9000 + 1000
        html = SAMPLE_HTML_TEMPLATE.format(
            name=f"Agency {idx_num} Digital",
            city="Mumbai",
            locality="Andheri West",
            pin="400053",
            phone=f"98201{idx_num:05d}"[:10],
            email=f"hello@agency{idx_num}.in",
            year=2018,
            team_size=25,
            ceo="Rahul Verma",
        )
        soup = BeautifulSoup(html, "html.parser")
        txt = soup.get_text(" ", strip=True)
        title = soup.title.get_text(strip=True) if soup.title else ""
        return {
            "root_url": url,
            "domain": url.replace("https://", ""),
            "crawled_pages": [{"url": url + "/contact", "page_type": "contact", "title": title, "text": txt, "soup": soup}],
            "status": "completed",
            "error": "",
            "combined_text": txt,
            "page_titles": [title],
        }

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "campaign_bench.db")
            init_db(tmp_db)
            from app.services import persistence as _pers, exporter as _exp
            with (
                patch("app.config.DATABASE_PATH", tmp_db),
                patch("app.services.persistence.DATABASE_PATH", tmp_db),
                patch("app.services.orchestrator.create_research_run", lambda **kw: _pers.create_research_run(db_path=tmp_db, **kw)),
                patch("app.services.orchestrator.update_research_run", lambda run_id, **kw: _pers.update_research_run(run_id, db_path=tmp_db, **kw)),
                patch("app.services.orchestrator.save_checkpoint", lambda run_id, stage, **kw: _pers.save_checkpoint(run_id, stage, db_path=tmp_db, **kw)),
                patch("app.services.orchestrator.get_latest_checkpoint", lambda run_id: _pers.get_latest_checkpoint(run_id, db_path=tmp_db)),
                patch("app.services.orchestrator.save_companies_batch", lambda items: _pers.save_companies_batch(items, db_path=tmp_db)),
                patch("app.services.exporter.DATA_DIR", Path(tmpdir)),
                patch("app.services.orchestrator.DATA_DIR", Path(tmpdir)),
                patch("app.services.orchestrator.export_csv", lambda leads, fn: _exp.export_csv(leads, str(Path(tmpdir) / fn))),
                patch("app.services.orchestrator.export_discovery_csv", lambda recs, fn: _exp.export_discovery_csv(recs, str(Path(tmpdir) / fn))),
                patch("app.services.public_web_discovery.PublicWebDiscoveryGateway.run_discovery", _fake_discovery),
                patch("app.services.orchestrator.crawl_website", _fake_crawl),
                patch("app.services.query_generator.CITY_LOCALITIES_MAP", {"mumbai": list(shard_map.keys())}),
            ):
                res = execute_multi_locality_campaign(
                    city="Mumbai",
                    category="Digital Marketing",
                    target_limit=20,
                    state="Maharashtra",
                    phone_required=True,
                )
            snap = METRICS_COLLECTOR.snapshot()
            raw_shard_qualified = sum(s.get("qualified", 0) for s in res.get("campaign_shards", []))
            final_qualified = res.get("qualified", 0)
            return {
                "shards_total": len(shard_map),
                "shards_completed": sum(1 for s in res.get("campaign_shards", []) if s.get("status") == "completed"),
                "discovered": res.get("discovered", 0),
                "raw_shard_qualified_sum": raw_shard_qualified,
                "deduplicated_qualified": final_qualified,
                "leads_with_phone": res.get("leads_with_phone", 0),
                "dedupe_compression_pct": round(100.0 * (1.0 - final_qualified / max(1, raw_shard_qualified)), 2) if raw_shard_qualified else 0.0,
                "duration_seconds": res.get("duration_seconds", 0.0),
                "stage_timings": snap["pipeline_stages"],
                "shard_telemetry": snap["campaign_shards"],
            }
    finally:
        if old_key is not None:
            os.environ["GEMINI_API_KEY"] = old_key
        else:
            os.environ.pop("GEMINI_API_KEY", None)


def get_git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(PROJECT_ROOT), "rev-parse", "--short", "HEAD"],
            text=True,
            timeout=5,
        ).strip()
    except Exception:
        return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description="Dakini AI Performance Audit Harness")
    parser.add_argument("--live-ai", action="store_true", help="Include live Gemini API extraction benchmark")
    parser.add_argument("--only-live-ai", action="store_true", help="Run ONLY live Gemini AI vs. Regex + local HTTP CRM benchmarks")
    parser.add_argument("--output", type=str, default="", help="Optional path to write JSON results")
    args = parser.parse_args()

    if args.only_live_ai:
        print("[audit] Running live Gemini AI vs. Regex + local HTTP CRM benchmarks...", flush=True)
        ai_data = benchmark_ai_vs_regex(live_ai=True)
        crm_data = benchmark_crm_automation()
        payload = {"ai_extraction_benchmark": ai_data, "crm_automation_benchmark": crm_data}
        if args.output:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(f"[audit] Live AI & CRM results saved to {out_path}", flush=True)
        else:
            print(json.dumps(payload, indent=2))
        return

    from app.config import (
        AI_EXTRACTION_TIMEOUT_SECONDS,
        CRAWLER_MAX_CONCURRENCY,
        CRAWLER_MAX_DEPTH,
        CRAWLER_MAX_PAGES_PER_DOMAIN,
        CRAWLER_REQUEST_DELAY_SECONDS,
        GEMINI_API_KEY,
        GEMINI_MODEL,
        USE_SUPABASE,
    )

    print("[audit] 1/5 Auditing storage and SQLite WAL database...", flush=True)
    storage_data = audit_storage()
    db_data = audit_database()

    print("[audit] 2/5 Profiling RAM lifecycle across fresh subprocesses...", flush=True)
    ram_data = benchmark_ram_lifecycle()

    print("[audit] 3/5 Running core CPU, concurrency, and pipeline microbenchmarks...", flush=True)
    micro_data = benchmark_core_microbenchmarks()

    print(f"[audit] 4/5 Benchmarking AI vs. Regex extraction (live_ai={args.live_ai})...", flush=True)
    ai_data = benchmark_ai_vs_regex(live_ai=args.live_ai)

    print("[audit] 5/5 Benchmarking CRM automation & isolated multi-locality campaign...", flush=True)
    crm_data = benchmark_crm_automation()
    campaign_data = benchmark_campaign_pipeline()

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "project_root": str(PROJECT_ROOT),
        "git_commit": get_git_commit(),
        "runtime": {
            "python_version": platform.python_version(),
            "implementation": platform.python_implementation(),
            "architecture": platform.machine(),
            "os": f"{platform.system()} {platform.release()}",
            "logical_cpus": os.cpu_count(),
        },
        "config": {
            "CRAWLER_MAX_CONCURRENCY": CRAWLER_MAX_CONCURRENCY,
            "CRAWLER_MAX_PAGES_PER_DOMAIN": CRAWLER_MAX_PAGES_PER_DOMAIN,
            "CRAWLER_MAX_DEPTH": CRAWLER_MAX_DEPTH,
            "CRAWLER_REQUEST_DELAY_SECONDS": CRAWLER_REQUEST_DELAY_SECONDS,
            "GEMINI_MODEL_CONFIGURED": GEMINI_MODEL,
            "GEMINI_KEY_CONFIGURED": bool(GEMINI_API_KEY and GEMINI_API_KEY != "your-gemini-api-key-here"),
            "AI_EXTRACTION_TIMEOUT_SECONDS": AI_EXTRACTION_TIMEOUT_SECONDS,
            "USE_SUPABASE": USE_SUPABASE,
        },
        "storage": storage_data,
        "database": db_data,
        "ram_lifecycle": ram_data,
        "core_microbenchmarks": micro_data,
        "ai_extraction_benchmark": ai_data,
        "crm_automation_benchmark": crm_data,
        "campaign_pipeline_benchmark": campaign_data,
    }

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"[audit] Results saved to {out_path}", flush=True)
    else:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
