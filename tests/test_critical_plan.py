"""Dakini AI (Geographical Scraping System) — Automated Critical Test Plan Suite.

Adapts and automates all sections of the Critical Test Plan (Functional, Negative/Edge Cases,
Smoke, Sanity, Accelerated Soak, Recovery, Restart/Resume, Output Integrity, Completeness,
Performance Tiers, Logging/Observability, and Security/Robustness) in complete isolation
using temporary SQLite databases and output directories (zero production DB side effects).
"""
from __future__ import annotations

import csv
import gc
import io
import json
import os
import re
import sqlite3
import tempfile
import time
import tracemalloc
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from bs4 import BeautifulSoup
import requests

from app.main import get_industries, health, home
from app.services import exporter as exporter_mod
from app.services import persistence as persistence_mod
from app.services.crawl_policy import check_crawl_permission, detect_anti_bot_or_auth, is_safe_public_url
from app.services.crawler import crawl_website
from app.services.crm_service import format_leads_payload, send_payload_to_crm
from app.services.dedupe import IndexedDeduplicator
from app.services.extraction import (
    ExtractedBusinessProfile,
    _FAILED_GEMINI_KEYS,
    _RESOLVED_GEMINI_MODEL,
    _extract_with_ai,
    extract_business_data,
    normalize_indian_phone,
)
from app.services.industry_classifier import classify_industry
from app.services.location_verifier import verify_location
from app.services.metrics_collector import METRICS_COLLECTOR
from app.services.orchestrator import execute_autonomous_run, execute_multi_locality_campaign
from app.services.scoring import score_lead
from app.services.validation import validate_lead


def _make_agency_html(
    *,
    name: str,
    city: str,
    locality: str,
    pin: str,
    phone: str = "",
    email: str = "",
    ceo: str = "",
    year: str = "",
    team: str = "",
    extra_html: str = "",
    links_html: str = "",
) -> str:
    phone_html = f'<a href="tel:{phone}">{phone}</a>' if phone else ""
    email_html = f'<a href="mailto:{email}">{email}</a>' if email else ""
    ceo_html = f"<p>Founder and CEO: {ceo}.</p>" if ceo else ""
    year_html = f"<p>Founded in {year}.</p>" if year else ""
    team_html = f"<p>Our team of {team} employees delivers B2B ROI.</p>" if team else ""
    return f"""<!doctype html>
<html>
<head>
  <title>{name} | Digital Marketing & SEO Agency in {city}</title>
  <meta name="description" content="{name} is a digital marketing, SEO, and performance marketing agency in {locality}, {city}." />
</head>
<body>
  <header><h1>{name}</h1><nav>{links_html}</nav></header>
  <main>
    <p>Services: search engine optimization, performance marketing, PPC management, social media marketing, lead generation.</p>
    {year_html}
    {team_html}
    {ceo_html}
    <section id="contact">
      <h2>Head Office</h2>
      <p>Corporate Office: 4th Floor, {locality} Business Tower, {city} - {pin}, India.</p>
      {phone_html}
      {email_html}
    </section>
    {extra_html}
  </main>
  <footer>© 2026 {name}. All rights reserved.</footer>
</body>
</html>"""


def _isolated_orchestrator_patches(tmpdir: str, tmp_db: str):
    """Return a list of patch context managers isolating orchestrator DB & CSV outputs to tmpdir."""
    return [
        patch("app.config.DATABASE_PATH", tmp_db),
        patch("app.services.persistence.DATABASE_PATH", tmp_db),
        patch("app.services.orchestrator.create_research_run", lambda **kw: persistence_mod.create_research_run(db_path=tmp_db, **kw)),
        patch("app.services.orchestrator.update_research_run", lambda run_id, **kw: persistence_mod.update_research_run(run_id, db_path=tmp_db, **kw)),
        patch("app.services.orchestrator.save_checkpoint", lambda run_id, stage, **kw: persistence_mod.save_checkpoint(run_id, stage, db_path=tmp_db, **kw)),
        patch("app.services.orchestrator.get_latest_checkpoint", lambda run_id: persistence_mod.get_latest_checkpoint(run_id, db_path=tmp_db)),
        patch("app.services.orchestrator.save_companies_batch", lambda items: persistence_mod.save_companies_batch(items, db_path=tmp_db)),
        patch("app.services.url_frontier.UrlFrontier.add_urls_batch", lambda self, items: len(items)),
        patch("app.services.url_frontier.UrlFrontier.fetch_batch", lambda self, batch_size=50, urls=None: []),
        patch("app.services.url_frontier.UrlFrontier.mark_batch", lambda self, updates: None),
        patch("app.services.exporter.DATA_DIR", Path(tmpdir)),
        patch("app.services.orchestrator.DATA_DIR", Path(tmpdir)),
        patch("app.services.orchestrator.export_csv", lambda leads, fn: exporter_mod.export_csv(leads, str(Path(tmpdir) / fn))),
        patch("app.services.orchestrator.export_discovery_csv", lambda recs, fn: exporter_mod.export_discovery_csv(recs, str(Path(tmpdir) / fn))),
        patch("app.services.crm_service.trigger_auto_crm_sync", lambda **kw: None),
    ]


class TestPhase1SmokeAndConnectivity(unittest.TestCase):
    """Sections 2.1 (Source Connectivity) & 4 (Smoke Test)."""

    def test_2_1_source_connectivity_and_ssl_fallback(self):
        html = _make_agency_html(
            name="ConnectFirst Digital",
            city="Mumbai",
            locality="Andheri West",
            pin="400053",
            phone="+919820111222",
            email="hello@connectfirst.in",
        )
        ok_resp = MagicMock(status_code=200, ok=True, text=html, url="https://connectfirst.in/")

        with (
            patch("app.services.crawler.check_crawl_permission", return_value=(True, "Allowed")),
            patch("app.services.crawler.apply_domain_politeness", return_value=None),
            patch("app.services.crawler._SESSION.get", side_effect=[requests.exceptions.SSLError("cert"), ok_resp]),
        ):
            res = crawl_website("https://connectfirst.in", max_pages=1)

        self.assertEqual(res["status"], "completed")
        self.assertEqual(len(res["crawled_pages"]), 1)
        self.assertIn("ConnectFirst Digital", res["page_titles"][0])

    def test_4_smoke_checklist_offline(self):
        self.assertEqual(health(), {"status": "ok"})
        home_resp = home()
        self.assertTrue(Path(home_resp.path).exists())
        industries = get_industries()
        self.assertEqual(len(industries), 13)
        self.assertTrue(any(i["name"] == "Digital Marketing" and i["status"] == "active" for i in industries))

        html = _make_agency_html(
            name="SmokeTest Media",
            city="Mumbai",
            locality="Bandra West",
            pin="400050",
            phone="+919820199888",
            email="info@smoketestmedia.in",
            ceo="Rohan Mehta",
            year="2019",
            team="25",
        )
        soup = BeautifulSoup(html, "html.parser")
        txt = soup.get_text(" ", strip=True)
        pages = [{"url": "https://example.smoketest.in/contact", "page_type": "contact", "title": "SmokeTest Media", "text": txt, "soup": soup}]
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            biz = extract_business_data("https://example.smoketest.in", pages, city="Mumbai", state="Maharashtra")
        validated = validate_lead(biz)
        score, _ = score_lead(validated, target_category="Digital Marketing")
        validated["lead_quality_score"] = score

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = exporter_mod.export_csv([validated], str(Path(tmpdir) / "smoke.csv"))
            self.assertTrue(Path(csv_path).exists())
            self.assertGreater(Path(csv_path).stat().st_size, 50)
        self.assertEqual(validated["phone"], "+919820199888")
        self.assertEqual(validated["email"], "info@smoketestmedia.in")
        self.assertGreaterEqual(score, 60)


class TestPhase2FunctionalAccuracyPaginationDedupe(unittest.TestCase):
    """Sections 2.2 (Extraction), 2.3 (15-Record Accuracy), 2.4 (Pagination/Shards), 2.5 (Duplicates)."""

    def test_2_2_extraction_all_critical_b2b_fields_regex_and_ai(self):
        html = _make_agency_html(
            name="Meridian Digital Pvt Ltd",
            city="Pune",
            locality="Baner",
            pin="411045",
            phone="+919823045678",
            email="contact@meridiandigital.in",
            ceo="Vikram Deshmukh",
            year="2017",
            team="40",
        )
        soup = BeautifulSoup(html, "html.parser")
        txt = soup.get_text(" ", strip=True)
        pages = [{"url": "https://meridiandigital.in/contact", "page_type": "contact", "title": "Meridian Digital Pvt Ltd", "text": txt, "soup": soup}]

        # Deterministic path
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            biz = extract_business_data("https://meridiandigital.in", pages, city="Pune", state="Maharashtra")
        loc = verify_location("Pune", "Maharashtra", "India", "", pages)
        ind = classify_industry(biz["company_name"], txt, ["Meridian Digital Pvt Ltd"], "Digital Marketing")
        biz["location_type"] = loc["location_type"]
        biz["locality"] = loc["locality"]
        biz["industry_subcategory"] = ind["subcategory"]
        biz["services"] = ind["services"]
        val = validate_lead(biz)
        sc, _ = score_lead(val, "Digital Marketing")

        self.assertEqual(val["phone"], "+919823045678")
        self.assertEqual(val["email"], "contact@meridiandigital.in")
        self.assertEqual(val["contact_person"], "Vikram Deshmukh")
        self.assertEqual(val["company_age"], "Founded 2017")
        self.assertEqual(val["company_size"], "40 employees")
        self.assertEqual(loc["location_type"], "headquarters")
        self.assertEqual(loc["locality"], "Baner")
        self.assertTrue(ind["is_match"])
        self.assertGreaterEqual(sc, 85)
        self.assertGreaterEqual(len(val["evidence_items"]), 4)

        # Mocked AI structured JSON path:
        # 1) On complete pages where Regex already got all 5 core fields, Selective AI skips Gemini (saves quota!)
        ai_payload = {
            "official_business_name": "Meridian Digital Pvt Ltd",
            "decision_makers": [{"name": "Vikram Deshmukh", "role": "Founder & CEO"}],
            "direct_phones": ["+919823045678"],
            "verified_emails": ["contact@meridiandigital.in"],
            "year_founded": 2017,
            "team_size_bracket": "11-50",
            "primary_services": ["SEO", "Performance Marketing"],
            "physical_address": {"city": "Pune", "state": "Maharashtra", "locality": "Baner", "pin": "411045"},
        }
        mock_resp = MagicMock(ok=True, status_code=200)
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": json.dumps(ai_payload)}]}}],
            "usageMetadata": {"promptTokenCount": 420, "candidatesTokenCount": 140, "totalTokenCount": 560},
        }
        _FAILED_GEMINI_KEYS.clear()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "AQ.test-key-001"}), patch("app.services.extraction.requests.post", return_value=mock_resp) as mock_post_complete:
            ai_skipped_biz = extract_business_data("https://meridiandigital.in", pages, city="Pune", state="Maharashtra")
            mock_post_complete.assert_not_called()
        self.assertEqual(ai_skipped_biz["company_size"], "40 employees")

        # 2) On hard/incomplete pages where Regex misses leadership & size, Selective AI triggers and fills missing fields
        hard_pages = [{"url": "https://meridiandigital.in/contact", "page_type": "contact", "title": "Meridian Digital", "text": "Meridian Digital in Baner, Pune 411045. Reach us via form.", "soup": None}]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "AQ.test-key-001"}), patch("app.services.extraction.requests.post", return_value=mock_resp) as mock_post_hard:
            ai_biz = extract_business_data("https://meridiandigital.in", hard_pages, city="Pune", state="Maharashtra")
            mock_post_hard.assert_called_once()
        self.assertEqual(ai_biz["company_name"], "Meridian Digital Pvt Ltd")
        self.assertEqual(ai_biz["phone"], "+919823045678")
        self.assertEqual(ai_biz["contact_person"], "Vikram Deshmukh")
        self.assertEqual(ai_biz["company_size"], "11-50")
        self.assertEqual(ai_biz["locality"], "Baner")

    def test_2_3_data_accuracy_15_record_golden_corpus(self):
        cities = [
            ("Mumbai", "Maharashtra", "Andheri West", "400053", "+919820100001"),
            ("Bengaluru", "Karnataka", "Koramangala", "560034", "+919900100002"),
            ("Delhi", "Delhi", "Saket", "110017", "+919811100003"),
            ("Pune", "Maharashtra", "Baner", "411045", "+919823100004"),
            ("Hyderabad", "Telangana", "Madhapur", "500081", "+919848100005"),
            ("Bhubaneswar", "Odisha", "Saheed Nagar", "751007", "+919437100006"),
            ("Kolkata", "West Bengal", "Park Street", "700016", "+919830100007"),
            ("Chennai", "Tamil Nadu", "Guindy", "600032", "+919840100008"),
            ("Ahmedabad", "Gujarat", "Navrangpura", "380009", "+919825100009"),
            ("Jaipur", "Rajasthan", "Malviya Nagar", "302017", "+919829100010"),
            ("Mumbai", "Maharashtra", "Bandra West", "400050", "+912226834100"),
            ("Bengaluru", "Karnataka", "Indiranagar", "560038", "+918041298765"),
            ("Delhi", "Delhi", "Nehru Place", "110019", "+9118002664820"),
            ("Pune", "Maharashtra", "Viman Nagar", "411014", "+919822200014"),
            ("Hyderabad", "Telangana", "Gachibowli", "500032", "+919849200015"),
        ]
        matched = 0
        total = 0
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            for idx, (city, state, loc, pin, phone) in enumerate(cities):
                email = f"hello@golden{idx}.in"
                ceo = f"Aarav Sharma"
                year = str(2012 + (idx % 10))
                html = _make_agency_html(
                    name=f"Golden Agency {idx}",
                    city=city,
                    locality=loc,
                    pin=pin,
                    phone=phone,
                    email=email,
                    ceo=ceo,
                    year=year,
                    team=str(20 + idx),
                )
                soup = BeautifulSoup(html, "html.parser")
                txt = soup.get_text(" ", strip=True)
                pages = [{"url": f"https://golden{idx}.in/contact", "page_type": "contact", "title": f"Golden Agency {idx}", "text": txt, "soup": soup}]
                biz = extract_business_data(f"https://golden{idx}.in", pages, city=city, state=state)
                loc_res = verify_location(city, state, "India", "", pages)

                checks = [
                    biz["phone"] == phone,
                    biz["email"] == email,
                    biz["contact_person"] == ceo,
                    biz["company_age"] == f"Founded {year}",
                    loc_res["verified"] is True,
                    loc_res["locality"].lower() in loc.lower() and bool(loc_res["locality"]),
                ]
                matched += sum(1 for c in checks if c)
                total += len(checks)

        self.assertEqual(matched, total, f"Golden 15-record accuracy mismatch: {matched}/{total}")

    def test_2_4_multipage_crawl_priority_no_repeats_and_campaign_sharding(self):
        home_html = _make_agency_html(
            name="MultiPage Digital",
            city="Mumbai",
            locality="Powai",
            pin="400076",
            links_html=(
                '<a href="/about">About Us</a>'
                '<a href="/contact">Contact Us</a>'
                '<a href="/contact">Contact Duplicate Link</a>'
                '<a href="/services">Services</a>'
                '<a href="https://external-site.com/contact">External</a>'
            ),
        )
        contact_html = _make_agency_html(
            name="MultiPage Digital",
            city="Mumbai",
            locality="Powai",
            pin="400076",
            phone="+919820177777",
            email="sales@multipagedigital.in",
        )
        about_html = _make_agency_html(
            name="MultiPage Digital",
            city="Mumbai",
            locality="Powai",
            pin="400076",
            ceo="Neha Kulkarni",
            year="2016",
        )
        page_map = {
            "https://multipagedigital.in/": home_html,
            "https://multipagedigital.in/contact": contact_html,
            "https://multipagedigital.in/about": about_html,
        }
        visited_order: list[str] = []

        def _fake_fetch(url: str):
            visited_order.append(url)
            body = page_map.get(url, home_html)
            return MagicMock(status_code=200, ok=True, text=body, url=url)

        with (
            patch("app.services.crawler.check_crawl_permission", return_value=(True, "Allowed")),
            patch("app.services.crawler.apply_domain_politeness", return_value=None),
            patch("app.services.crawler._fetch_url_resilient", side_effect=_fake_fetch),
        ):
            crawl_res = crawl_website("https://multipagedigital.in", max_pages=3)

        self.assertEqual(crawl_res["status"], "completed")
        self.assertEqual(len(crawl_res["crawled_pages"]), 3)
        # Contact prioritized right after homepage, and duplicate /contact link not re-crawled
        self.assertEqual(crawl_res["crawled_pages"][0]["page_type"], "homepage")
        self.assertEqual(crawl_res["crawled_pages"][1]["page_type"], "contact")
        self.assertEqual(len(visited_order), len(set(visited_order)))

    def test_2_5_duplicate_handling_repeated_runs_and_overlapping_shards(self):
        deduper = IndexedDeduplicator()
        # Same company via legal suffix, www/bare domain, same phone on different domain, and CIN
        records = [
            {"company_name": "Alpha Growth Pvt Ltd", "website": "https://www.alphagrowth.in", "phone": "+919820155555", "city": "Mumbai", "cin": "U74999MH2018PTC123456"},
            {"company_name": "Alpha Growth Limited", "website": "https://alphagrowth.in", "email": "hi@alphagrowth.in", "city": "Mumbai"},
            {"company_name": "Alpha Digital Brand", "website": "https://alphabrand-alt.in", "phone": "+919820155555", "city": "Mumbai"},
            {"company_name": "Alpha Growth", "website": "https://other-branch.in", "city": "Pune", "cin": "U74999MH2018PTC123456"},
        ]
        for r in records:
            deduper.add_or_merge(r)
        merged = deduper.get_results()
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["email"], "hi@alphagrowth.in")
        self.assertEqual(merged[0]["phone"], "+919820155555")

        # Repeated persistence into isolated SQLite DB creates zero duplicate company OR evidence rows,
        # and run_id tagging isolates per-run counts while preserving historical leads.
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "dedupe.db")
            persistence_mod.init_db(tmp_db)
            rec_r1 = dict(merged[0], run_id="run_one", evidence_items=[{"field_name": "phone", "field_value": "+919820155555", "source_url": "https://alphagrowth.in", "evidence_excerpt": "AI extracted verified phone: +919820155555"}])
            rec_r2 = {"company_name": "Beta Growth", "website": "https://betagrowth.in", "phone": "+919820166666", "city": "Mumbai", "run_id": "run_two"}
            persistence_mod.save_companies_batch([rec_r1], db_path=tmp_db)
            persistence_mod.save_companies_batch([rec_r1], db_path=tmp_db)
            persistence_mod.save_companies_batch([rec_r2], db_path=tmp_db)
            conn = sqlite3.connect(tmp_db)
            try:
                cnt_all = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
                cnt_r1 = conn.execute("SELECT COUNT(*) FROM companies WHERE run_id = 'run_one'").fetchone()[0]
                cnt_r2 = conn.execute("SELECT COUNT(*) FROM companies WHERE run_id = 'run_two'").fetchone()[0]
                ev_cnt = conn.execute("SELECT COUNT(*) FROM company_evidence").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(cnt_all, 2)
            self.assertEqual(cnt_r1, 1)
            self.assertEqual(cnt_r2, 1)
            self.assertEqual(ev_cnt, 1)


class TestPhase3NegativeEdgeRecoveryRestart(unittest.TestCase):
    """Sections 3.1–3.4 (Negative/Edge), 8 (Recovery), and 9 (Restart/Resume)."""

    def test_3_1_missing_data_stored_safely(self):
        html = "<html><head><title>Minimal Agency</title></head><body><p>Digital marketing and SEO agency in Mumbai.</p></body></html>"
        soup = BeautifulSoup(html, "html.parser")
        pages = [{"url": "https://minimalagency.in", "page_type": "homepage", "title": "Minimal Agency", "text": soup.get_text(" ", strip=True), "soup": soup}]
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            biz = extract_business_data("https://minimalagency.in", pages, city="Mumbai")
        val = validate_lead(biz)
        sc, _ = score_lead(val, "Digital Marketing")

        self.assertEqual(val["company_name"], "Minimal Agency")
        self.assertEqual(val["phone"], "")
        self.assertEqual(val["email"], "")
        self.assertEqual(val["company_age"], "unknown")
        self.assertEqual(val["company_size"], "unknown")
        self.assertGreaterEqual(sc, 0)
        self.assertLessEqual(sc, 100)

    def test_3_2_invalid_data_sanitized_without_crash(self):
        self.assertEqual(normalize_indian_phone("+911234567890"), "")
        self.assertEqual(normalize_indian_phone("9999999999"), "")
        self.assertEqual(normalize_indian_phone("0000000000"), "")
        self.assertEqual(normalize_indian_phone("not-a-phone"), "")

        bad_html = """<html><head><title>BadData Studio</title>
        <script type="application/ld+json">{MALFORMED JSON!!!</script></head>
        <body>
          <p>Digital marketing agency. Call 1234567890 or 9999999999. Email: logo@site.png, test@example.com.</p>
          <p>Our founder was inspired by Steve Jobs. Office: Mumbai 400053. © 2026 BadData Studio.</p>
        </body></html>"""
        soup = BeautifulSoup(bad_html, "html.parser")
        pages = [{"url": "https://baddata.in/about", "page_type": "about", "title": "BadData Studio", "text": soup.get_text(" ", strip=True), "soup": soup}]
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            biz = extract_business_data("https://baddata.in", pages, city="Delhi")
        loc_delhi = verify_location("Delhi", "Delhi", "India", "", pages)

        self.assertEqual(biz["phone"], "")
        self.assertEqual(biz["email"], "")
        self.assertEqual(biz["contact_person"], "")
        self.assertEqual(biz["company_age"], "unknown")
        # Mumbai PIN 400053 must NOT verify as Delhi HQ
        self.assertFalse(loc_delhi["verified"])

        # Pydantic schema safely coerces bad AI values
        prof = ExtractedBusinessProfile(
            official_business_name=None,
            year_founded="not_a_year",
            direct_phones="invalid_not_a_list",
            decision_makers=["bad_entry"],
            physical_address="invalid",
        )
        self.assertEqual(prof.official_business_name, "")
        self.assertIsNone(prof.year_founded)
        self.assertEqual(prof.direct_phones, [])
        self.assertEqual(prof.decision_makers, [])
        self.assertIsNone(prof.physical_address)

    def test_3_3_empty_page_returns_zero_records_cleanly(self):
        empty_resp = MagicMock(status_code=200, ok=True, text="<html><body></body></html>", url="https://empty-site.in/")
        with (
            patch("app.services.crawler.check_crawl_permission", return_value=(True, "Allowed")),
            patch("app.services.crawler.apply_domain_politeness", return_value=None),
            patch("app.services.crawler._fetch_url_resilient", return_value=empty_resp),
        ):
            crawl_res = crawl_website("https://empty-site.in", max_pages=1)
        self.assertEqual(crawl_res["status"], "completed")
        ind = classify_industry("", crawl_res["combined_text"], crawl_res["page_titles"], "Digital Marketing")
        self.assertFalse(ind["is_match"])

    def test_3_4_invalid_and_unavailable_source_preserves_existing_data(self):
        # Invalid schemes & SSRF blocked cleanly
        ok_ftp, _ = is_safe_public_url("ftp://example.com")
        ok_ssrf, _ = is_safe_public_url("http://169.254.169.254/latest/meta-data")
        ok_local, _ = is_safe_public_url("http://localhost:8000/admin")
        self.assertFalse(ok_ftp)
        self.assertFalse(ok_ssrf)
        self.assertFalse(ok_local)

        # Temporarily unavailable source returns failed cleanly without touching existing DB
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "preserve.db")
            persistence_mod.init_db(tmp_db)
            persistence_mod.save_companies_batch(
                [{"company_name": "Existing Co", "website": "https://existing.in", "city": "Mumbai", "phone": "+919820100099"}],
                db_path=tmp_db,
            )
            with (
                patch("app.services.crawler.check_crawl_permission", return_value=(True, "Allowed")),
                patch("app.services.crawler.apply_domain_politeness", return_value=None),
                patch("app.services.crawler._fetch_url_resilient", side_effect=requests.exceptions.ConnectionError("DNS fail")),
            ):
                res = crawl_website("https://unreachable-domain-xyz.in", max_pages=1)
            self.assertEqual(res["status"], "failed")
            self.assertIn("Connection failed", res["error"])
            conn = sqlite3.connect(tmp_db)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0], 1)
            finally:
                conn.close()

    def test_8_recovery_ai_rate_limit_and_crm_503_retry(self):
        # 1. Transient HTTP 429 on Gemini must NOT permanently blacklist key, and must fall back to Regex
        _FAILED_GEMINI_KEYS.clear()
        _RESOLVED_GEMINI_MODEL.clear()
        METRICS_COLLECTOR.reset()
        r429 = MagicMock(ok=False, status_code=429, text='{"error":{"code":429,"message":"quota"}}')
        r200 = MagicMock(ok=True, status_code=200)
        r200.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": json.dumps({"official_business_name": "Recovered AI Agency", "direct_phones": ["+919820188888"]})}]}}],
            "usageMetadata": {"promptTokenCount": 300, "candidatesTokenCount": 80, "totalTokenCount": 380},
        }
        pages = [{"url": "https://recover.in/contact", "page_type": "contact", "title": "Recover Agency", "text": "Call +919820188888 or info@recover.in", "soup": None}]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "AQ.transient-test-key"}), patch("app.services.extraction.requests.post", side_effect=[r429, r200]):
            res1 = extract_business_data("https://recover.in", pages)
            self.assertEqual(res1["phone"], "+919820188888")  # Regex recovered seamlessly
            self.assertNotIn("AQ.transient-test-key", _FAILED_GEMINI_KEYS)
            res2 = extract_business_data("https://recover.in", pages)
            self.assertEqual(res2["company_name"], "Recovered AI Agency")  # Next call recovers to AI

        # 2. CRM retry on HTTP 503 -> 200
        crm_503 = MagicMock(status_code=503, text="Service Unavailable")
        crm_200 = MagicMock(status_code=200, text='{"ok":true}')
        with patch("app.services.crm_service.requests.post", side_effect=[crm_503, crm_200]), patch("app.services.crm_service.time.sleep", return_value=None):
            ok, code, _, err = send_payload_to_crm("https://crm.example/hook", {"leads": []}, max_retries=2)
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertEqual(err, "")

    def test_9_restart_and_resume_preserves_state_without_duplicates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "restart.db")
            persistence_mod.init_db(tmp_db)
            run_id = "run_restart_001"
            persistence_mod.create_research_run(run_id=run_id, industry="Digital Marketing", city="Mumbai", db_path=tmp_db)
            persistence_mod.save_checkpoint(run_id, "urls_discovered", checkpoint_data={"count": 3}, db_path=tmp_db)
            persistence_mod.save_companies_batch(
                [{"company_name": "Prior Agency", "website": "https://example.prior.in", "city": "Mumbai", "industry_category": "Digital Marketing", "phone": "+919820101010"}],
                db_path=tmp_db,
            )
            persistence_mod.update_research_run(run_id=run_id, execution_status="partially_completed", db_path=tmp_db)

            # Simulate worker restart picking up interrupted run
            interrupted = persistence_mod.get_queued_or_interrupted_run(db_path=tmp_db)
            self.assertIsNotNone(interrupted)
            self.assertEqual(interrupted["run_id"], run_id)

            html_prior = _make_agency_html(name="Prior Agency", city="Mumbai", locality="Andheri", pin="400053", phone="+919820101010", email="a@prior.in")
            html_new = _make_agency_html(name="Resumed Agency", city="Mumbai", locality="Bandra", pin="400050", phone="+919820102020", email="b@resumed.in")

            def _fake_disc(self, queries, **kw):
                return [
                    {"url": "https://example.prior.in", "domain": "example.prior.in", "query": "dm mumbai", "method": "mock", "title": "Prior Agency"},
                    {"url": "https://example.resumed.in", "domain": "example.resumed.in", "query": "dm mumbai", "method": "mock", "title": "Resumed Agency"},
                ]

            def _fake_crawl(url: str, max_pages: int = 3):
                h = html_prior if "prior" in url else html_new
                s = BeautifulSoup(h, "html.parser")
                t = s.get_text(" ", strip=True)
                return {"root_url": url, "domain": url.split("//")[1], "crawled_pages": [{"url": url, "page_type": "contact", "title": s.title.get_text(strip=True), "text": t, "soup": s}], "status": "completed", "error": "", "combined_text": t, "page_titles": [s.title.get_text(strip=True)]}

            patches = _isolated_orchestrator_patches(tmpdir, tmp_db) + [
                patch.dict(os.environ, {"GEMINI_API_KEY": ""}),
                patch("app.services.public_web_discovery.PublicWebDiscoveryGateway.run_discovery", _fake_disc),
                patch("app.services.orchestrator.crawl_website", _fake_crawl),
            ]
            with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], patches[10], patches[11], patches[12], patches[13], patches[14], patches[15], patches[16], patches[17]:
                res = execute_autonomous_run(city="Mumbai", category="Digital Marketing", limit=5, run_id=run_id, trigger_type="worker")

            self.assertEqual(res["qualified"], 2)
            run_row = persistence_mod.get_research_run(run_id, db_path=tmp_db)
            self.assertEqual(run_row["execution_status"], "completed")
            conn = sqlite3.connect(tmp_db)
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(cnt, 2)


class TestPhase4IntegrityCompletenessPerformanceSoakSecurity(unittest.TestCase):
    """Sections 5 (Sanity), 7 (Accelerated Soak), 10 (Output Integrity), 11 (Completeness),
    12 (Performance Tiers), 13 (Logging), and 14 (Security & Robustness)."""

    def test_5_sanity_ai_model_fallback_and_key_redaction(self):
        _FAILED_GEMINI_KEYS.clear()
        _RESOLVED_GEMINI_MODEL.clear()
        METRICS_COLLECTOR.reset()

        r404 = MagicMock(ok=False, status_code=404, text="model not found")
        r200 = MagicMock(ok=True, status_code=200)
        r200.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": json.dumps({"official_business_name": "Fallback Model Co"})}]}}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 30, "totalTokenCount": 130},
        }
        pages = [{"url": "https://sanity.in", "page_type": "homepage", "title": "Sanity", "text": "Digital marketing agency Mumbai", "soup": None}]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "AQ.sanity-secret-xyz", "GEMINI_MODEL": "gemini-2.0-flash"}), patch("app.services.extraction.requests.post", side_effect=[r404, r200]):
            prof = _extract_with_ai("https://sanity.in", pages)

        self.assertIsNotNone(prof)
        self.assertEqual(prof.official_business_name, "Fallback Model Co")
        self.assertEqual(_RESOLVED_GEMINI_MODEL.get("gemini-2.0-flash"), "gemini-3-flash-preview")

        # Verify API key redaction in telemetry on error
        METRICS_COLLECTOR.record_ai_call(
            url="https://x.in",
            model="gemini-3-flash-preview",
            endpoint_type="gemini_aq_key",
            status="request_error",
            error_reason="Failed url: https://generativelanguage.googleapis.com/v1beta?key=AQ.SUPERSECRET123",
        )
        ev = METRICS_COLLECTOR.snapshot()["ai_extraction"]["events"][-1]
        self.assertNotIn("AQ.SUPERSECRET123", ev["error_reason"])
        self.assertIn("[REDACTED]", ev["error_reason"])

    def test_10_11_13_output_integrity_completeness_and_logging(self):
        # 12 valid agencies + 3 disqualified (1 training course, 1 wrong city, 1 crawl fail)
        valid_urls = [f"https://example.complete-{i}.in" for i in range(12)]
        bad_urls = [
            "https://example.course-institute.in",
            "https://example.wrong-city.in",
            "https://example.broken-site.in",
        ]
        all_urls = valid_urls + bad_urls

        def _fake_disc(self, queries, **kw):
            return [{"url": u, "domain": u.split("//")[1], "query": "digital marketing mumbai", "method": "mock", "title": u.split("//")[1]} for u in all_urls]

        def _fake_crawl(url: str, max_pages: int = 3):
            if "broken-site" in url:
                return {"root_url": url, "domain": "example.broken-site.in", "crawled_pages": [], "status": "failed", "error": "Timeout", "combined_text": "", "page_titles": []}
            if "course-institute" in url:
                h = "<html><head><title>Digital Marketing Course Training Institute</title></head><body><p>Enroll in our digital marketing course fees 25000 in Mumbai.</p></body></html>"
            elif "wrong-city" in url:
                h = _make_agency_html(name="Delhi Only Agency", city="Delhi", locality="Saket", pin="110017", phone="+919811000001", email="d@delhi.in")
            else:
                idx = int(url.split("complete-")[1].split(".")[0])
                h = _make_agency_html(
                    name=f"Complete Agency {idx}",
                    city="Mumbai",
                    locality="Andheri West",
                    pin="400053",
                    phone=f"+91982012{idx:04d}",
                    email=f"info@complete{idx}.in",
                    ceo="Karan Shah",
                    year="2018",
                    team="30",
                )
            s = BeautifulSoup(h, "html.parser")
            t = s.get_text(" ", strip=True)
            return {"root_url": url, "domain": url.split("//")[1], "crawled_pages": [{"url": url + "/contact", "page_type": "contact", "title": s.title.get_text(strip=True), "text": t, "soup": s}], "status": "completed", "error": "", "combined_text": t, "page_titles": [s.title.get_text(strip=True)]}

        buf = io.StringIO()
        METRICS_COLLECTOR.reset()
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "complete.db")
            persistence_mod.init_db(tmp_db)
            patches = _isolated_orchestrator_patches(tmpdir, tmp_db) + [
                patch.dict(os.environ, {"GEMINI_API_KEY": ""}),
                patch("app.services.public_web_discovery.PublicWebDiscoveryGateway.run_discovery", _fake_disc),
                patch("app.services.orchestrator.crawl_website", _fake_crawl),
            ]
            with redirect_stdout(buf):
                with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], patches[10], patches[11], patches[12], patches[13], patches[14], patches[15], patches[16], patches[17]:
                    res = execute_autonomous_run(city="Mumbai", category="Digital Marketing", limit=25)

            # Section 11: Completeness — exact 12 qualified, exact 3 disqualified/failed accounted for
            self.assertEqual(res["qualified"], 12)
            self.assertEqual(res["leads_with_phone"], 12)
            statuses = {d["domain"]: d["pipeline_status"] for d in res["discovery_data"]}
            self.assertEqual(statuses.get("example.course-institute.in"), "disqualified_industry")
            self.assertEqual(statuses.get("example.wrong-city.in"), "disqualified_location")
            self.assertEqual(statuses.get("example.broken-site.in"), "crawl_failed")

            # Section 10: Output integrity — validate generated CSV (UTF-8-SIG BOM) & Excel (.xlsx)
            csv_file = Path(res["csv_file"])
            self.assertTrue(csv_file.exists())
            with open(csv_file, "r", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 12)
            for row in rows:
                self.assertTrue(row["website"].startswith("https://"))
                self.assertRegex(row["phone"], r"^\+91\d{10,11}$")
                self.assertNotIn("<html", row["company_name"].lower())
                self.assertNotIn("<script", row["company_name"].lower())
                sc_int = int(row["lead_quality_score"])
                self.assertGreaterEqual(sc_int, 0)
                self.assertLessEqual(sc_int, 100)

            xlsx_path = exporter_mod.export_excel(res["leads"], str(Path(tmpdir) / "integrity.xlsx"))
            self.assertTrue(Path(xlsx_path).exists())
            self.assertGreater(Path(xlsx_path).stat().st_size, 500)

        # Section 13: Logging & telemetry diagnostics check
        logs = buf.getvalue()
        self.assertIn("[orchestrator] Starting autonomous research run", logs)
        self.assertIn("[orchestrator] Discovered 15 candidate URLs", logs)
        self.assertIn("[orchestrator] Crawled 14/15 websites successfully", logs)
        self.assertIn("12 verified businesses (12 with phone)", logs)
        stages = METRICS_COLLECTOR.snapshot()["pipeline_stages"]
        for req_stage in ("queries", "discovery", "crawl_single", "classify", "location", "extraction", "validation_scoring", "dedupe_persist", "export", "total_run"):
            self.assertIn(req_stage, stages)

    def test_7_and_12_performance_tiers_and_accelerated_soak_stability(self):
        html = _make_agency_html(
            name="SoakTest Digital",
            city="Mumbai",
            locality="Andheri West",
            pin="400053",
            phone="+919820166666",
            email="ops@soaktest.in",
            ceo="Meera Nair",
            year="2018",
            team="45",
        )
        gc.collect()
        tracemalloc.start()
        base_heap, _ = tracemalloc.get_traced_memory()

        window_times: list[float] = []
        deduper = IndexedDeduplicator()
        errors = 0
        total_records = 600  # 5 windows of 120 records each (accelerated soak + medium/large tier check)

        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            for w in range(5):
                t0 = time.perf_counter()
                for j in range(120):
                    idx = w * 120 + j
                    try:
                        soup = BeautifulSoup(html, "html.parser")
                        txt = soup.get_text(" ", strip=True)
                        pages = [{"url": f"https://soak{idx}.in/contact", "page_type": "contact", "title": f"SoakTest {idx}", "text": txt, "soup": soup}]
                        biz = extract_business_data(f"https://soak{idx}.in", pages, city="Mumbai")
                        val = validate_lead(biz)
                        val["lead_quality_score"], _ = score_lead(val, "Digital Marketing")
                        deduper.add_or_merge(val)
                    except Exception:
                        errors += 1
                window_times.append(time.perf_counter() - t0)

        peak_heap, _ = tracemalloc.get_traced_memory()
        del deduper
        gc.collect()
        post_gc_heap, _ = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        self.assertEqual(errors, 0)
        # No progressive slowdown: last window should stay within 2.5x of first window
        self.assertLess(window_times[-1], max(window_times[0] * 2.5, 2.0))
        # Post-GC heap growth stays tightly bounded (< 8 MB residual over baseline)
        self.assertLess((post_gc_heap - base_heap) / (1024 * 1024), 8.0)

    def test_14_security_and_robustness_inputs(self):
        # 1. Anti-bot / CAPTCHA detection
        blocked_403, _ = detect_anti_bot_or_auth(403, "Forbidden")
        blocked_429, _ = detect_anti_bot_or_auth(429, "Too many requests")
        blocked_cf, _ = detect_anti_bot_or_auth(200, "<html><div class='cf-browser-verification'>Please verify you are a human</div></html>")
        self.assertTrue(blocked_403 and blocked_429 and blocked_cf)

        # 2. Huge 500 KB text + XSS + Unicode + SQL-injection-like company name
        huge_text = ("Digital marketing SEO Mumbai 400053 " * 15000) + " <script>alert(1)</script> ₹ मुम्बई +919820133333"
        pages = [{"url": "https://sec-test.in/contact", "page_type": "contact", "title": "O'Reilly'; DROP TABLE companies;--", "text": huge_text, "soup": None}]
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            biz = extract_business_data("https://sec-test.in", pages, city="Mumbai")
        self.assertEqual(biz["phone"], "+919820133333")

        # Parameterized SQLite insert must NOT execute injected DROP TABLE
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "sec.db")
            persistence_mod.init_db(tmp_db)
            persistence_mod.save_companies_batch([biz], db_path=tmp_db)
            conn = sqlite3.connect(tmp_db)
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(cnt, 1)

        # 3. Malformed Gemini response structure (missing candidates / non-JSON text) handled cleanly
        bad_ai_resp = MagicMock(ok=True, status_code=200)
        bad_ai_resp.json.return_value = {"candidates": [{"content": {"parts": [{"text": "NOT VALID JSON {{{{"}]}}]}
        _FAILED_GEMINI_KEYS.clear()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "AQ.malformed-test"}), patch("app.services.extraction.requests.post", return_value=bad_ai_resp):
            prof = _extract_with_ai("https://sec-test.in", pages)
        self.assertIsNone(prof)

        # 4. CRM payload formatting handles special characters & unicode safely
        payload = format_leads_payload([{"company_name": "₹ मुम्बई <Agency> & Co", "website": "https://u.in", "phone": "+919820133333"}], "webhook", "Mumbai")
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertIn("मुम्बई", serialized)


if __name__ == "__main__":
    unittest.main()
