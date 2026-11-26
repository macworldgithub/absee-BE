"""
eraPower Service Data Fetcher & MongoDB Feeder (era_sync.py)
============================================================
Fetches live Service reports from Pentana eraPower via Playwright, transforms them
into ABSee's exact report schemas, and upserts them into MongoDB (`absee_reports`).

Usage:
    python era_sync.py                       # Scrape stores 01 & 20 for current MTD, feed MongoDB
    python era_sync.py --headed              # Show browser window while scraping
    python era_sync.py --all-stores          # Scrape all 8 rooftops from era.ROOFTOPS
    python era_sync.py --stores 01,20        # Scrape specific store codes
    python era_sync.py --start 01/11/2026 --end 25/11/2026
    python era_sync.py --from-cache          # Skip scraping; re-parse cached CSVs & feed MongoDB
    python era_sync.py --skip-ro-review      # Download bulk CSVs only (reuse cached RO Reviews)
    python era_sync.py --ro-review-only      # Scrape RO Reviews only (skip bulk CSV downloads)
    python era_sync.py --force-ro-review     # Ignore incremental smart TTL and refresh all Open ROs
    python era_sync.py --workers 2           # Number of parallel Playwright browsers for RO Review
    python era_sync.py --no-db               # Scrape CSVs only without writing to MongoDB
"""

import csv
import json
import os
import re
import sys
import time
import calendar
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, date, timezone, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright
from pymongo import MongoClient, UpdateOne

import era

# ── STORE <-> DEALER ID MAPPING ───────────────────────────────────────────────

STORE_META = {
    "01": {"dealerId": 794, "name": "Booran Cheltenham", "shortName": "Cheltenham", "eraLabel": "01| Booran Cheltenham"},
    "20": {"dealerId": 785, "name": "Cranbourne Hyundai & Chery", "shortName": "Cranbourne", "eraLabel": "20| Cranbourne Hyundai"},
    "40": {"dealerId": 40,  "name": "South Morang Hyundai", "shortName": "South Morang HY", "eraLabel": "40| South Morang Hyundai"},
    "50": {"dealerId": 50,  "name": "Dandenong Mitsubishi & Hyundai", "shortName": "Dandenong M&H", "eraLabel": "50| Dandenong Mitsubishi & Hyundai"},
    "51": {"dealerId": 51,  "name": "Cranbourne MG/MITS/KIA", "shortName": "Cranbourne MMK", "eraLabel": "51| Cranbourne MG/MITS/KIA"},
    "52": {"dealerId": 52,  "name": "Dandenong NI & KI", "shortName": "Dandenong NI/KI", "eraLabel": "52| Dandenong NI & KI"},
    "70": {"dealerId": 70,  "name": "South Morang KIA", "shortName": "South Morang KIA", "eraLabel": "70| South Morang KIA"},
    "90": {"dealerId": 90,  "name": "Berwick MG & Hyundai", "shortName": "Berwick M&H", "eraLabel": "90| Berwick MG & Hyundai"},
}

GROUP_DEALER_ID = 783
GROUP_DEALER_NAME = "Booran Cheltenham Group"

DEPT_CODE_MAP = {
    "H": "GMSV SERVICE",
    "A": "Isuzu Service",
    "K": "KIA",
    "M": "Metro Trains",
    "D": "PREDELIVERY",
    "P": "SATURDAY SERVICE",
    "S": "SERVICE",
    "C": "Skoda",
    "R": "USED INTERNAL",
}

MAKE_CODE_MAP = {
    "CY": "Chery",
    "CF": "Chery",
    "HY": "Hyundai",
    "KI": "Kia",
    "IA": "Isuzu Ute",
    "SK": "Skoda",
    "GM": "Holden",
    "MG": "MG",
    "MI": "Mitsubishi",
    "NI": "Nissan",
    "MZ": "Mazda",
    "TO": "Toyota",
    "SU": "Suzuki",
    "VW": "Volkswagen",
    "FO": "Ford",
    "MB": "Mercedes-Benz",
    "CH": "Chery",
}

PIE_PALETTE = [
    ("#3366cc", "#24478f"),
    ("#dc3912", "#9e290d"),
    ("#ff9900", "#b86e00"),
    ("#109618", "#0b6610"),
    ("#990099", "#660066"),
    ("#0099c6", "#006b8b"),
    ("#dd4477", "#9b2f53"),
]

ROOT_DIR = Path(__file__).resolve().parent
BASE_DL_DIR = Path(os.environ.get("ERA_DOWNLOAD_DIR") or (ROOT_DIR / "erapower_service_downloads"))


# ── HELPERS ───────────────────────────────────────────────────────────────────

def parse_float(val, default=0.0):
    if val is None:
        return default
    s = str(val).strip().replace(",", "").replace("$", "").replace("*", "").replace("^", "")
    if not s or s in ("-", "N/A", "A", "U", "S", "L"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def parse_int(val, default=0):
    return int(round(parse_float(val, float(default))))


def parse_era_date(val):
    if not val:
        return None
    s = str(val).strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def parse_ampm_minutes(val):
    """Parse '03:45pm' or '14:30' into minutes since midnight."""
    if not val:
        return None
    s = str(val).strip().lower()
    for fmt in ("%I:%M%p", "%H:%M", "%I:%M %p"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.hour * 60 + dt.minute
        except ValueError:
            pass
    return None


def compute_duration_hours(start_str, finish_str):
    m1 = parse_ampm_minutes(start_str)
    m2 = parse_ampm_minutes(finish_str)
    if m1 is None or m2 is None:
        return 0.0
    diff = m2 - m1
    if diff < 0:
        diff += 24 * 60
    return round(diff / 60.0, 4)


def count_workdays(d1: date, d2: date) -> int:
    if d2 < d1:
        return 1
    days = 0
    cur = d1.toordinal()
    end = d2.toordinal()
    while cur <= end:
        if date.fromordinal(cur).weekday() < 5:
            days += 1
        cur += 1
    return max(1, days)


def month_workdays(d: date) -> int:
    last_day = calendar.monthrange(d.year, d.month)[1]
    return count_workdays(date(d.year, d.month, 1), date(d.year, d.month, last_day))


def load_env_mongo_uri():
    if os.environ.get("MONGO_URI"):
        return os.environ["MONGO_URI"]
    candidates = [
        ROOT_DIR / ".env.local",
        ROOT_DIR / ".env",
        ROOT_DIR.parent / ".env.local",
        ROOT_DIR.parent / ".env",
        ROOT_DIR / "absee-BE" / ".env",
    ]
    for env_path in candidates:
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "MONGO_URI":
                    return v.strip().strip('"').strip("'")
    raise RuntimeError("MONGO_URI not found in environment or .env/.env.local/absee-BE/.env")


def read_csv_rows(path: Path):
    if not path.exists():
        return [], []
    with path.open("r", encoding="utf-8", errors="ignore", newline="") as f:
        reader = list(csv.reader(f))
    if not reader:
        return [], []
    headers = [h.strip() for h in reader[0]]
    rows = [r for r in reader[1:] if any(str(c).strip() for c in r)]
    return headers, rows


# ── PLAYWRIGHT ERA NAVIGATION & EXPORT HELPERS ────────────────────────────────

def click_xmlid(page, xmlid, wait_sec=0.9):
    el, _ = era.find_in_frames(page, f"span[xmlid='{xmlid}']", timeout_sec=5.0, must_visible=True)
    if not el:
        return False
    try:
        el.click(timeout=3000)
    except Exception:
        el.evaluate("e => e.click()")
    time.sleep(wait_sec)
    era.dismiss_in_page_modal(page)
    return True


def go_service_root(page):
    for _ in range(5):
        if era.find_in_frames(page, "span[xmlid='ServcRptMenu']", timeout_sec=0.4, must_visible=True)[0]:
            return True
        if era.find_in_frames(page, "span[xmlid='ServcMenu']", timeout_sec=0.4, must_visible=True)[0]:
            click_xmlid(page, "ServcMenu")
            return True
        era.exit_once(page)
        time.sleep(0.6)
    return False


def exit_to_service_menu(page, steps=2):
    for _ in range(steps):
        if era.find_in_frames(page, "span[xmlid='ServcRptMenu']", timeout_sec=0.35, must_visible=True)[0]:
            return
        era.exit_once(page)
        time.sleep(0.6)


def click_actbar(page, actions):
    if isinstance(actions, str):
        actions = [actions]
    for f in [page] + list(page.frames):
        if "vactbar" not in (f.url or "").lower():
            continue
        for act in actions:
            try:
                loc = f.locator(f"div[action='{act}']")
                if loc.count() > 0 and loc.first.is_visible():
                    loc.first.click()
                    return True
            except Exception:
                pass
        for act in actions:
            try:
                ok = f.evaluate(
                    f"""() => {{
                        const want = {act!r}.replace(/\\s+/g, '').toLowerCase();
                        for (const el of document.querySelectorAll('div[action], .ActUpButton')) {{
                            const t = (el.getAttribute('action') || el.innerText || '').replace(/\\s+/g, '').toLowerCase();
                            if (t === want && el.offsetParent !== null) {{
                                el.click();
                                return true;
                            }}
                        }}
                        return false;
                    }}"""
                )
                if ok:
                    return True
            except Exception:
                pass
    return False


def set_input_val(page, selector, val):
    el, _ = era.find_in_frames(page, selector, timeout_sec=4.0)
    if not el:
        return False
    try:
        el.click()
        el.press("Control+A")
        el.fill(val)
    except Exception:
        el.evaluate(f"e => {{ e.value = {val!r}; }}")
    era.fire_change(el)
    era.wait_for_ajax(page, max_wait=1.5)
    return True


def set_select_val(page, selector, val):
    el, _ = era.find_in_frames(page, selector, timeout_sec=4.0)
    if not el:
        return False
    try:
        el.select_option(value=val)
    except Exception:
        try:
            el.evaluate(f"s => {{ s.value = {val!r}; }}")
        except Exception:
            return False
    try:
        el.evaluate("""(sel) => {
            if (window.VRE) {
                try { window.VRE.prefield(sel);       } catch(e) {}
                try { window.VRE.setSubmitQueue(sel); } catch(e) {}
                try { window.VRE.onChangeSelect(sel); } catch(e) {}
            }
            if (typeof sel.onchange === 'function') {
                try { sel.onchange(); } catch(e) {}
            }
            if (window.VSC && typeof window.VSC.CheckCatSel === 'function' && sel.id === 'selSvcCategory') {
                try { window.VSC.CheckCatSel(); } catch(e) {}
            }
            if (window.VRE) {
                try { window.VRE.postfield(sel);      } catch(e) {}
            }
            sel.dispatchEvent(new Event('change', { bubbles: true }));
        }""")
    except Exception:
        era.fire_change(el)
    era.wait_for_ajax(page, max_wait=1.5)
    return True


def wait_report_populated(page, max_wait=25.0):
    deadline = time.time() + max_wait
    while time.time() < deadline:
        kind, _ = era.dismiss_in_page_modal(page)
        if kind and kind != "admin_warning":
            return False
        for f in [page] + list(page.frames):
            ul = (f.url or "").lower()
            if any(x in ul for x in ("vmenu", "vnavbar", "vactbar", "vtoolbar", "vapplicationheader", "vheartbeat", "vbreadcrumb", "vstatus", "about:blank")):
                continue
            try:
                st = f.evaluate(
                    """() => {
                        const txt = (document.body?.innerText || '').replace(/\\u00a0/g, ' ');
                        const m = txt.match(/Row\\s+\\d+\\s+of\\s+(\\d+)/i);
                        const rows = m ? parseInt(m[1], 10) : -1;
                        const first = document.querySelector("input[id^='searchresults_'], input[id*='AtbOne']");
                        const firstVal = first ? first.value.trim() : '';
                        return { rows, firstVal };
                    }"""
                )
                if st and (st["rows"] > 1 or st["firstVal"]):
                    return True
            except Exception:
                pass
        time.sleep(0.4)
    return False


def download_screen_csv(page, dest: Path, timeout_ms=35000):
    era.dismiss_in_page_modal(page)
    exp, _ = era.find_in_frames(page, "img#Exp, img[name='Exp'], .TableExportUpButton", timeout_sec=6.0, must_visible=True)
    if not exp:
        print(f"    ✗ Export icon not found for {dest.name}", flush=True)
        return False
    for attempt in range(1, 3):
        try:
            with page.expect_download(timeout=timeout_ms) as dl_info:
                if attempt == 1:
                    exp.click(force=True)
                else:
                    exp.evaluate("e => e.click()")
            dl = dl_info.value
            dl.save_as(str(dest.resolve()))
            try:
                dl.delete()
            except Exception:
                pass
            lines = dest.read_text(encoding="utf-8", errors="ignore").splitlines()
            print(f"    ✓ {dest.name} ({max(0, len(lines)-1)} rows)", flush=True)
            return True
        except Exception as e:
            kind, msg = era.dismiss_in_page_modal(page)
            if kind == "no_stock":
                print(f"    - {dest.name} (0 rows: {msg})", flush=True)
                return True
            if attempt == 2:
                print(f"    ✗ Failed {dest.name}: {e}", flush=True)
                return False
            time.sleep(1.0)
    return False


def fetch_store_csvs(page, store_code: str, start_str: str, end_str: str, week_start_str: str, out_dir: Path, aa_state: dict = None):
    meta = STORE_META[store_code]
    rooftop = {"store": store_code, "name": meta["name"].replace(" ", "").replace("&", "_").replace("/", "_")}
    if not era.select_rooftop(page, rooftop):
        print(f"  ✗ Skipping store {store_code} (rooftop switch failed)", flush=True)
        return False

    # 1. Open RO Report
    print("  [1/6] Open RO Report...", flush=True)
    go_service_root(page)
    if click_xmlid(page, "ServcRptMenu") and click_xmlid(page, "ServcOpenRoRpt"):
        click_actbar(page, ["Show Report", "ShowReport"])
        wait_report_populated(page, max_wait=25.0)
        era.wait_for_ajax(page, max_wait=3.0)
        download_screen_csv(page, out_dir / f"{store_code}_open_ro.csv")
        exit_to_service_menu(page, steps=2)

    # 2. ERO Time Report (Non Productive Only)
    print("  [2/6] ERO Time Report (Non-Prod)...", flush=True)
    go_service_root(page)
    if click_xmlid(page, "ServcTechMenu") and click_xmlid(page, "ServcEroTimeReport"):
        set_input_val(page, "#txtStartDate", start_str)
        set_input_val(page, "#txtEndDate", end_str)
        chk, _ = era.find_in_frames(page, "#chkNonProductive", timeout_sec=2.5)
        if chk and not chk.is_checked():
            chk.check()
        click_actbar(page, ["ShowReport", "Show Report"])
        wait_report_populated(page, max_wait=25.0)
        era.wait_for_ajax(page, max_wait=3.0)
        download_screen_csv(page, out_dir / f"{store_code}_ero_nonprod.csv")
        exit_to_service_menu(page, steps=2)

    # 3. RO Time Report
    print("  [3/6] RO Time Report...", flush=True)
    go_service_root(page)
    if click_xmlid(page, "ServcRptMenu") and click_xmlid(page, "ServcRoTimeReport"):
        set_input_val(page, "#txtStartDate", start_str)
        set_input_val(page, "#txtEndDate", end_str)
        click_actbar(page, ["Show Report", "ShowReport"])
        wait_report_populated(page, max_wait=40.0)
        era.wait_for_ajax(page, max_wait=4.0)
        download_screen_csv(page, out_dir / f"{store_code}_ro_time.csv", timeout_ms=45000)
        exit_to_service_menu(page, steps=2)

    # 4. Tech Available Hours Report
    print("  [4/6] Tech Available Hours...", flush=True)
    go_service_root(page)
    if click_xmlid(page, "ServcRptMenu") and click_xmlid(page, "CheckDiaryTime"):
        set_input_val(page, "#txtWeekStartDate", week_start_str)
        click_actbar(page, ["Show Report", "ShowReport"])
        wait_report_populated(page, max_wait=20.0)
        era.wait_for_ajax(page, max_wait=2.5)
        download_screen_csv(page, out_dir / f"{store_code}_tech_avail_hrs.csv")
        exit_to_service_menu(page, steps=2)

    # 5. Advisor Performance Report (ALL, Customer, Warranty, Internal) - fresh entry per category
    print("  [5/7] Advisor Performance Reports (ALL / C / W / I)...", flush=True)
    for cat in ("ALL", "C", "W", "I"):
        go_service_root(page)
        if not click_xmlid(page, "ServcRptMenu"):
            continue
        if not click_xmlid(page, "ServcAdvPerfRpt", wait_sec=1.5):
            continue
        set_input_val(page, "#dtStartDate", start_str)
        set_input_val(page, "#dtEndDate", end_str)
        if cat != "ALL":
            for f in [page] + list(page.frames):
                if "servcadvperfrpt" in (f.url or "").lower():
                    try:
                        f.locator("#selSvcCategory").select_option(value=cat)
                        time.sleep(1.5)
                        era.wait_for_ajax(page, max_wait=3.0)
                    except Exception:
                        pass
                    break
        click_actbar(page, ["Show Report", "ShowReport"])
        time.sleep(2.0)
        era.wait_for_ajax(page, max_wait=5.0)
        wait_report_populated(page, max_wait=20.0)
        download_screen_csv(page, out_dir / f"{store_code}_adv_perf_{cat}.csv")
        exit_to_service_menu(page, steps=2)

    # 6. Activity Analysis (Group + Store Category & RO-Detail)
    aa_path = out_dir / "activity_analysis.csv"
    already_fetched = aa_state["fetched"] if aa_state is not None else False
    print("  [6/7] Activity Analysis (Group + Store Details)...", flush=True)
    go_service_root(page)
    if click_xmlid(page, "ServcP3626", wait_sec=1.5):
        set_input_val(page, "#dtStartDate", start_str)
        set_input_val(page, "#dtEndDate", end_str)
        time.sleep(1.8)
        era.wait_for_ajax(page, max_wait=4.0)
        if not already_fetched:
            if download_screen_csv(page, aa_path) and aa_state is not None:
                aa_state["fetched"] = True

        # Drill into this store's Activity Analysis via real Playwright click
        clicked_store = False
        _, f_aa = era.find_in_frames(page, "input#ServcActivity_StoreDesc", timeout_sec=5.0, must_visible=True)
        if f_aa:
            try:
                match_idx = f_aa.evaluate(
                    f"""() => {{
                        const inputs = document.querySelectorAll("input#ServcActivity_StoreDesc");
                        for (let i = 0; i < inputs.length; i++) {{
                            if ((inputs[i].value || "").trim().startsWith("{store_code}|")) return i;
                        }}
                        return -1;
                    }}"""
                )
                if match_idx >= 0:
                    f_aa.locator("input#ServcActivity_StoreDesc").nth(match_idx).click()
                    clicked_store = True
            except Exception as e:
                print(f"    ! AA store click warning: {e}", flush=True)

        if clicked_store:
            time.sleep(2.5)
            era.wait_for_ajax(page, max_wait=4.0)
            det_ok = False
            for _ in range(12):
                if click_actbar(page, ["Details"]):
                    det_ok = True
                    break
                time.sleep(0.5)
            if det_ok:
                time.sleep(3.5)
                era.wait_for_ajax(page, max_wait=5.0)
                _, f_sa = era.find_in_frames(page, "input[id='ServcActivity_Category']", timeout_sec=6.0, must_visible=True)
                if f_sa:
                    # 6a. Scrape Category table directly from DOM
                    try:
                        cat_rows = f_sa.evaluate(
                            """() => {
                                const cats = document.querySelectorAll("input[id='ServcActivity_Category']");
                                const types = document.querySelectorAll("input[id='ServcActivity_Type']");
                                const rng = document.querySelectorAll("input[id='ServcActivity_Range']");
                                const mtd = document.querySelectorAll("input[id='ServcActivity_MTD']");
                                const ytd = document.querySelectorAll("input[id='ServcActivity_YTD']");
                                const out = [];
                                for (let i = 0; i < cats.length; i++) {
                                    const c = (cats[i]?.value || '').trim();
                                    const t = (types[i]?.value || '').trim();
                                    if (c || t) {
                                        out.push([c, t, (rng[i]?.value || '').trim(), (mtd[i]?.value || '').trim(), (ytd[i]?.value || '').trim()]);
                                    }
                                }
                                return out;
                            }"""
                        )
                        if cat_rows:
                            cat_dest = out_dir / f"{store_code}_aa_category.csv"
                            with cat_dest.open("w", encoding="utf-8", newline="") as cf:
                                w = csv.writer(cf)
                                w.writerow(["category", "type", "date range", "current mtd", "fiscal ytd"])
                                w.writerows(cat_rows)
                            print(f"    ✓ {cat_dest.name} ({len(cat_rows)} rows)", flush=True)
                    except Exception as e:
                        print(f"    ! AA category scrape warning: {e}", flush=True)

                    # 6b. Export RO-Detail only if ServcActivity_RONo table is populated (>1 row)
                    try:
                        ro_cnt = f_sa.evaluate("() => Array.from(document.querySelectorAll(\"input[id='ServcActivity_RONo']\")).filter(e => (e.value||'').trim()).length")
                        if ro_cnt > 1:
                            exps = f_sa.locator("img#Exp, .TableExportUpButton")
                            for idx in range(exps.count()):
                                loc = exps.nth(idx)
                                if not loc.is_visible():
                                    continue
                                tmp_dl = out_dir / f"{store_code}_aa_exp_{idx}.csv"
                                try:
                                    with page.expect_download(timeout=20000) as dl_info:
                                        loc.click(force=True)
                                    dl_info.value.save_as(str(tmp_dl.resolve()))
                                    first_line = tmp_dl.read_text(encoding="utf-8", errors="ignore").splitlines()[0].lower()
                                    if "ro number" in first_line:
                                        ro_dest = out_dir / f"{store_code}_aa_ro_detail.csv"
                                        tmp_dl.replace(ro_dest)
                                        lns = ro_dest.read_text(encoding="utf-8", errors="ignore").splitlines()
                                        print(f"    ✓ {ro_dest.name} ({max(0, len(lns)-1)} rows)", flush=True)
                                    else:
                                        tmp_dl.unlink(missing_ok=True)
                                except Exception:
                                    tmp_dl.unlink(missing_ok=True)
                    except Exception:
                        pass
        exit_to_service_menu(page, steps=4)

    # 7. RO Edit Listing (Accounting Entry)
    print("  [7/7] RO Edit Listing (Accounting)...", flush=True)
    go_service_root(page)
    if click_xmlid(page, "ServcRptMenu") and click_xmlid(page, "ServcRoEditList", wait_sec=1.5):
        rdo, _ = era.find_in_frames(page, "#rdoReportType0", timeout_sec=3.0)
        if rdo:
            try:
                rdo.check()
            except Exception:
                pass
        set_input_val(page, "#txtStartingDate", start_str)
        set_input_val(page, "#txtEndingDate", end_str)
        click_actbar(page, ["Show Report", "ShowReport"])
        wait_report_populated(page, max_wait=30.0)
        era.wait_for_ajax(page, max_wait=3.5)
        download_screen_csv(page, out_dir / f"{store_code}_ro_edit_acct.csv", timeout_ms=40000)
        exit_to_service_menu(page, steps=3)

    return True


def _load_ro_review_cache_from_db(dealer_ids):
    out = {did: {} for did in dealer_ids}
    try:
        mongo_uri = load_env_mongo_uri()
        client = MongoClient(mongo_uri, serverSelectionTimeoutMS=8000)
        db = client.get_default_database()
        for doc in db.ro_review_cache.find({"dealerId": {"$in": list(dealer_ids)}}):
            doc.pop("_id", None)
            out[int(doc["dealerId"])][str(doc["roNo"])] = doc
        client.close()
    except Exception:
        pass
    return out


def _flush_ro_review_cache(dealer_id: int, cache_path: Path, cache_dict: dict, no_db=False):
    cache_path.write_text(json.dumps(cache_dict, indent=2), encoding="utf-8")
    if no_db or not cache_dict:
        return
    try:
        mongo_uri = load_env_mongo_uri()
        client = MongoClient(mongo_uri, serverSelectionTimeoutMS=10000)
        db = client.get_default_database()
        db.ro_review_cache.create_index([("dealerId", 1), ("roNo", 1)], unique=True)
        ops = [
            UpdateOne(
                {"dealerId": dealer_id, "roNo": ro_no},
                {"$set": rec},
                upsert=True,
            )
            for ro_no, rec in cache_dict.items()
        ]
        if ops:
            db.ro_review_cache.bulk_write(ops, ordered=False)
        client.close()
    except Exception as e:
        print(f"    ! MongoDB ro_review_cache flush warning: {e}", flush=True)


def _scrape_single_ro_review(page, ro_no: str, dealer_id: int):
    # Ensure we are on main RO Review tab (#NavBut0)
    nb0, _ = era.find_in_frames(page, "#NavBut0", timeout_sec=1.5, must_visible=True)
    if nb0:
        try:
            nb0.click()
            time.sleep(0.25)
        except Exception:
            pass

    inp, fr_main = era.find_in_frames(page, "#txtRoNo", timeout_sec=3.0, must_visible=True)
    if not inp:
        return None

    if inp.input_value().strip():
        click_actbar(page, ["Cancel"])
        era.wait_for_ajax(page, max_wait=1.5)
        for _ in range(20):
            inp, fr_main = era.find_in_frames(page, "#txtRoNo", timeout_sec=0.2, must_visible=True)
            if inp and not inp.input_value().strip():
                break
            time.sleep(0.1)
        if not inp:
            return None

    try:
        inp.click(force=True)
        inp.fill(ro_no, force=True)
        era.fire_change(inp)
        inp.press("Enter")
    except Exception:
        return None

    # Poll up to 5s for RO Review fields to populate
    loaded = False
    for step_i in range(50):
        if step_i % 5 == 0:
            kind, _ = era.dismiss_in_page_modal(page)
            if kind and kind != "admin_warning":
                return None
        try:
            st = fr_main.evaluate(
                """() => {
                    const r = (document.getElementById('txtRoNo')?.value || '').trim();
                    const c = (document.getElementById('txtCustName')?.value || '').trim();
                    const a = (document.getElementById('txtAdvName')?.value || '').trim();
                    const g = (document.querySelector("input[id='searchresults_AtbOne']")?.value || '').trim();
                    return {r, ok: Boolean(c || a || g)};
                }"""
            )
            if st["r"] == ro_no and st["ok"]:
                loaded = True
                break
        except Exception:
            pass
        time.sleep(0.1)

    if not loaded:
        return None

    main_data = fr_main.evaluate(
        """() => {
            const g = id => (document.getElementById(id)?.value || '').trim();
            const ones = document.querySelectorAll("input[id='searchresults_AtbOne']");
            const twos = document.querySelectorAll("input[id='searchresults_AtbAmtTwo']");
            const threes = document.querySelectorAll("input[id='searchresults_AtbAmtThree']");
            const fours = document.querySelectorAll("input[id='searchresults_AtbAmtFour']");
            const charges = {};
            for (let i = 0; i < ones.length; i++) {
                const k = (ones[i]?.value || '').trim();
                if (k) charges[k] = [twos[i]?.value || '0', threes[i]?.value || '0', fours[i]?.value || '0'];
            }
            const j_op = document.querySelectorAll("input[id='searchresults$1_FldOne']");
            const j_st = document.querySelectorAll("input[id='searchresults$1_FldThree']");
            const j_amt = document.querySelectorAll("input[id='searchresults$1_FldFour']");
            const j_sts = document.querySelectorAll("input[id='searchresults$1_FldFive']");
            const jobs = [];
            for (let i = 0; i < j_op.length; i++) {
                const op = (j_op[i]?.value || '').trim();
                if (op) jobs.push({op, saleType: (j_st[i]?.value || '').trim(), amount: j_amt[i]?.value || '0', status: (j_sts[i]?.value || '').trim()});
            }
            return {
                deptCode: g('txtRoDept'), deptDesc: g('txtRoDeptDesc'),
                advNo: g('txtAdvNo'), advName: g('txtAdvName'),
                custNo: g('txtCustNo'), custName: g('txtCustName'),
                rego: g('txtRegoNo'), vin: g('txtSerialNo'),
                stockNo: g('txtStockNo'), roDateIn: g('txtRoDateIn'),
                promDate: g('txtPromDate'), charges, jobs,
            };
        }"""
    )

    charges_clean = {
        k: {
            "c": parse_float(v[0]),
            "w": parse_float(v[1]),
            "i": parse_float(v[2]),
        }
        for k, v in main_data.get("charges", {}).items()
    }

    # Read GP Summary (#NavBut5) only if RO has non-zero charges or jobs
    gp_summary = {
        "customer": {"sales": 0.0, "cost": 0.0, "gp": 0.0, "gpPct": 0.0},
        "warranty": {"sales": 0.0, "cost": 0.0, "gp": 0.0, "gpPct": 0.0},
        "internal": {"sales": 0.0, "cost": 0.0, "gp": 0.0, "gpPct": 0.0},
        "totals": {"sales": 0.0, "cost": 0.0, "gp": 0.0, "gpPct": 0.0},
    }
    has_charges_or_jobs = any(
        (v["c"] != 0.0 or v["w"] != 0.0 or v["i"] != 0.0)
        for v in charges_clean.values()
    ) or bool(main_data.get("jobs"))
    if has_charges_or_jobs:
        nb5, _ = era.find_in_frames(page, "#NavBut5", timeout_sec=0.3, must_visible=True)
        if nb5:
            try:
                nb5.click()
                rows_gp = []
                matched_at = None
                for step_i in range(35):
                    gp_fr = next((fr for fr in page.frames if "servcrogp" in (fr.url or "").lower()), None)
                    if gp_fr:
                        try:
                            res_gp = gp_fr.evaluate(
                                """() => {
                                    const rno = (document.getElementById('WIPROCESS_RoNo')?.value || '').trim();
                                    const o = document.querySelectorAll("input[id='searchresults$15_AtbOne']");
                                    const s = document.querySelectorAll("input[id='searchresults$15_AtbTwo']");
                                    const c = document.querySelectorAll("input[id='searchresults$15_AtbThree']");
                                    const g = document.querySelectorAll("input[id='searchresults$15_AtbFour']");
                                    const p = document.querySelectorAll("input[id='searchresults$15_AtbFive']");
                                    const rows = Array.from(o).map((_, i) => [o[i]?.value || '', s[i]?.value || '', c[i]?.value || '', g[i]?.value || '', p[i]?.value || '']);
                                    return {rno, rows};
                                }"""
                            )
                            if res_gp["rno"] == ro_no:
                                if matched_at is None:
                                    matched_at = step_i
                                rows = res_gp["rows"]
                                has_tot = any((r[0] or "").strip().lower() == "totals" for r in rows)
                                has_num = any((r[1] or "").strip() or (r[2] or "").strip() for r in rows)
                                if (len(rows) >= 1 and has_num) or (has_tot and step_i - matched_at >= 6) or (step_i - matched_at >= 10):
                                    rows_gp = rows
                                    break
                        except Exception:
                            pass
                    time.sleep(0.1)
                for lbl, sv, cv, gv, pv in rows_gp:
                    lk = (lbl or "").strip().lower()
                    if lk in gp_summary:
                        gp_summary[lk] = {
                            "sales": parse_float(sv),
                            "cost": parse_float(cv),
                            "gp": parse_float(gv),
                            "gpPct": parse_float(pv),
                        }
            except Exception:
                pass

    # Read Labor Time (#NavBut2) across up to 5 pages
    tech_hours = defaultdict(float)
    total_labor_hrs = 0.0
    last_clock_dt = None
    nb2, _ = era.find_in_frames(page, "#NavBut2", timeout_sec=1.0, must_visible=True)
    if nb2:
        try:
            nb2.click()
            lt_fr = None
            seen_at = None
            for step_i in range(25):
                cand = next((fr for fr in page.frames if "servclbrtime" in (fr.url or "").lower()), None)
                if cand:
                    if seen_at is None:
                        seen_at = step_i
                    try:
                        has_lt = cand.evaluate("() => document.querySelectorAll(\"input[id='searchresults_AtbAmtSix']\").length > 0")
                        if has_lt or (step_i - seen_at >= 5):
                            lt_fr = cand
                            break
                    except Exception:
                        pass
                time.sleep(0.1)
            if lt_fr:
                for _pg in range(5):
                    lt_info = lt_fr.evaluate(
                        """() => {
                            const t = document.querySelectorAll("input[id='searchresults_AtbThree']");
                            const d = document.querySelectorAll("input[id='searchresults_Date']");
                            const h = document.querySelectorAll("input[id='searchresults_AtbAmtSix']");
                            const rows = [];
                            for (let i = 0; i < h.length; i++) {
                                const tech = (t[i]?.value || '').trim();
                                const dt = (d[i]?.value || '').trim();
                                const hrs = (h[i]?.value || '').trim();
                                if (tech || hrs) rows.push([tech, dt, hrs]);
                            }
                            const pgTxt = (document.querySelector('#InfoTable')?.innerText || '').replace(/\\s+/g, ' ');
                            return {rows, pgTxt};
                        }"""
                    )
                    for tno, dt_s, hrs_s in lt_info.get("rows", []):
                        h_val = parse_float(hrs_s)
                        if h_val > 0 and tno:
                            tech_hours[tno] += h_val
                            total_labor_hrs += h_val
                        d_obj = parse_era_date(dt_s)
                        if d_obj and (last_clock_dt is None or d_obj > last_clock_dt):
                            last_clock_dt = d_obj
                    m_pg = re.search(r"Page\s+(\d+)\s+of\s+(\d+)", lt_info.get("pgTxt", ""), re.I)
                    if not m_pg or int(m_pg.group(1)) >= int(m_pg.group(2)):
                        break
                    nxt = lt_fr.locator("img[id='%3E%3E']")
                    if nxt.count() > 0 and nxt.first.is_visible():
                        nxt.first.click(force=True)
                        time.sleep(0.6)
                        era.wait_for_ajax(page, max_wait=2.0)
                    else:
                        break
        except Exception:
            pass

    return {
        "dealerId": dealer_id,
        "roNo": ro_no,
        "deptCode": main_data.get("deptCode", ""),
        "deptDesc": main_data.get("deptDesc", ""),
        "advNo": main_data.get("advNo", ""),
        "advName": main_data.get("advName", ""),
        "custNo": main_data.get("custNo", ""),
        "custName": main_data.get("custName", ""),
        "rego": main_data.get("rego", ""),
        "vin": main_data.get("vin", ""),
        "stockNo": main_data.get("stockNo", ""),
        "roDateIn": main_data.get("roDateIn", ""),
        "promDate": main_data.get("promDate", ""),
        "charges": charges_clean,
        "jobs": [
            {"op": j["op"], "saleType": j["saleType"], "amount": parse_float(j["amount"]), "status": j["status"]}
            for j in main_data.get("jobs", [])
        ],
        "gpSummary": gp_summary,
        "totalLaborHrs": round(total_labor_hrs, 2),
        "techHours": {k: round(v, 2) for k, v in tech_hours.items()},
        "lastClockDate": last_clock_dt.strftime("%d/%m/%y") if last_clock_dt else "",
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
    }


def _load_ro_time_latest_dates(csv_path: Path) -> dict:
    """Return latest clocking `date` per `ro_no` from a store's `ro_time.csv`."""
    latest = {}
    _, rt_rows = read_csv_rows(csv_path)
    for r in rt_rows:
        if len(r) < 3:
            continue
        dt_str = r[0].strip()
        ro_no = r[2].strip()
        if not ro_no or dt_str == "02/08/1968":
            continue
        dt = parse_era_date(dt_str)
        if dt and (ro_no not in latest or dt > latest[ro_no]):
            latest[ro_no] = dt
    return latest


def _select_pending_ro_reviews(open_ro_nos, cache_dict, ro_time_latest, today_dt, now_ts, force=False):
    """Decide which Open ROs need RO Review scraping for fast Mon-Fri incremental runs."""
    counts = {"new": 0, "clocked": 0, "weekly": 0, "stale": 0, "forced": 0, "skipped": 0}
    pending = []
    seen = set()
    for ro_no in open_ro_nos:
        if ro_no in seen:
            continue
        seen.add(ro_no)
        if force:
            pending.append(ro_no)
            counts["forced"] += 1
            continue
        rec = cache_dict.get(ro_no)
        if not rec:
            pending.append(ro_no)
            counts["new"] += 1
            continue
        try:
            fetched_dt = datetime.fromisoformat(str(rec.get("fetchedAt", "")))
            age_sec = now_ts - fetched_dt.timestamp()
            fetched_date = fetched_dt.astimezone().date()
        except Exception:
            pending.append(ro_no)
            counts["stale"] += 1
            continue

        if age_sec < 12 * 3600:
            counts["skipped"] += 1
        elif ro_no in ro_time_latest and ro_time_latest[ro_no] >= fetched_date:
            pending.append(ro_no)
            counts["clocked"] += 1
        elif age_sec >= 7 * 86400:
            pending.append(ro_no)
            counts["stale"] += 1
        else:
            digits = re.sub(r"\D", "", ro_no)
            bucket = (int(digits) % 5) if digits else (sum(ord(c) for c in ro_no) % 5)
            if today_dt.weekday() < 5 and bucket == today_dt.weekday() and age_sec >= 20 * 3600:
                pending.append(ro_no)
                counts["weekly"] += 1
            else:
                counts["skipped"] += 1
    return pending, counts


def fetch_ro_reviews(store_codes, out_dir: Path, headless=True, no_db=False, limit=None, workers=4, force=False):
    dealer_ids = [STORE_META[sc]["dealerId"] for sc in store_codes]
    db_caches = {} if no_db else _load_ro_review_cache_from_db(dealer_ids)
    now_ts = time.time()
    today_dt = date.today()

    pending_by_store = {}
    reasons_by_store = {}
    caches_by_store = {}

    for sc in store_codes:
        did = STORE_META[sc]["dealerId"]
        c_path = out_dir / f"{sc}_ro_review_cache.json"
        cache_dict = {}
        if c_path.exists():
            try:
                cache_dict.update(json.loads(c_path.read_text(encoding="utf-8")))
            except Exception:
                pass
        for ro_no, rec in db_caches.get(did, {}).items():
            if ro_no not in cache_dict:
                cache_dict[ro_no] = rec
        caches_by_store[sc] = cache_dict

        _, oro_rows = read_csv_rows(out_dir / f"{sc}_open_ro.csv")
        open_ro_nos = [r[3].strip() for r in oro_rows if len(r) > 3 and r[3].strip()]
        ro_time_latest = _load_ro_time_latest_dates(out_dir / f"{sc}_ro_time.csv")
        pending, counts = _select_pending_ro_reviews(
            open_ro_nos, cache_dict, ro_time_latest, today_dt, now_ts, force=force
        )
        if limit is not None and limit > 0:
            pending = pending[:limit]
        pending_by_store[sc] = pending
        reasons_by_store[sc] = counts

    tot_pending = sum(len(v) for v in pending_by_store.values())
    print("\n" + "=" * 62, flush=True)
    for sc in store_codes:
        c = reasons_by_store[sc]
        print(
            f"  [{sc}] RO Review plan: pending={len(pending_by_store[sc])} "
            f"(new={c['new']}, clocked={c['clocked']}, weekly={c['weekly']}, "
            f"stale={c['stale']}, forced={c['forced']}, cached_ok={c['skipped']})",
            flush=True,
        )
    if tot_pending == 0:
        print("  RO Review cache is up-to-date for all Open ROs ✓", flush=True)
        print("=" * 62, flush=True)
        return caches_by_store

    workers = max(1, int(workers or 1))
    print(f"  Scraping RO Review for {tot_pending} Open ROs ({ {sc: len(v) for sc, v in pending_by_store.items()} }, workers={workers})", flush=True)
    print("=" * 62, flush=True)

    for sc in store_codes:
        pending = pending_by_store[sc]
        if not pending:
            continue
        meta = STORE_META[sc]
        did = meta["dealerId"]
        rooftop = {"store": sc, "name": meta["name"].replace(" ", "").replace("&", "_").replace("/", "_")}
        cache_dict = caches_by_store[sc]
        c_path = out_dir / f"{sc}_ro_review_cache.json"
        cache_lock = threading.Lock()
        state = {"done": 0, "ok": 0}
        t_start = time.time()

        n_w = min(workers, len(pending))
        chunks = [pending[i::n_w] for i in range(n_w)]

        def _worker(worker_id: int, chunk: list):
            if worker_id > 1:
                time.sleep((worker_id - 1) * 3.0)
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=headless, args=["--start-maximized"])
                ctx = browser.new_context(viewport={"width": 1600, "height": 900})
                page = ctx.new_page()
                page.on("dialog", lambda d: d.accept())
                try:
                    era.login(page)
                    switched = False
                    for _try in range(2):
                        try:
                            if era.select_rooftop(page, rooftop):
                                switched = True
                                break
                        except Exception:
                            pass
                        time.sleep(2.0)
                    if not switched:
                        print(f"  ✗ [W{worker_id}] RO Review skipping store {sc} (rooftop switch failed)", flush=True)
                        return
                    go_service_root(page)
                    if not click_xmlid(page, "ServcBillingDisp", wait_sec=1.5):
                        print(f"  ✗ [W{worker_id}] Failed to open ServcBillingDisp for store {sc}", flush=True)
                        return

                    for ro_no in chunk:
                        rec = None
                        try:
                            rec = _scrape_single_ro_review(page, ro_no, did)
                            if rec is None:
                                exit_to_service_menu(page, steps=2)
                                go_service_root(page)
                                click_xmlid(page, "ServcBillingDisp", wait_sec=1.0)
                                rec = _scrape_single_ro_review(page, ro_no, did)
                        except Exception as e:
                            print(f"    ! [W{worker_id}] RO {ro_no} err: {e}", flush=True)
                            try:
                                go_service_root(page)
                                click_xmlid(page, "ServcBillingDisp", wait_sec=1.0)
                            except Exception:
                                pass

                        with cache_lock:
                            state["done"] += 1
                            if rec:
                                cache_dict[ro_no] = rec
                                state["ok"] += 1
                            done_n = state["done"]
                            ok_n = state["ok"]
                            if done_n % 25 == 0 or done_n == len(pending):
                                _flush_ro_review_cache(did, c_path, dict(cache_dict), no_db=no_db)
                                elapsed = time.time() - t_start
                                rate = done_n / max(0.1, elapsed)
                                eta_min = ((len(pending) - done_n) / max(0.01, rate)) / 60.0
                                print(f"    [{sc}] RO Review {done_n}/{len(pending)} (ok={ok_n}, elapsed={elapsed:.0f}s, ETA={eta_min:.1f}m)", flush=True)
                finally:
                    browser.close()

        with ThreadPoolExecutor(max_workers=n_w) as ex:
            futs = [ex.submit(_worker, wi + 1, ch) for wi, ch in enumerate(chunks)]
            for fut in as_completed(futs):
                try:
                    fut.result()
                except Exception as we:
                    print(f"  ! Worker error on store {sc}: {we}", flush=True)

        with cache_lock:
            _flush_ro_review_cache(did, c_path, dict(cache_dict), no_db=no_db)

    return caches_by_store


def fetch_all_stores(store_codes, start_str, end_str, week_start_str, out_dir: Path, headless=True):
    out_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            downloads_path=str(out_dir.resolve()),
            args=["--start-maximized"],
        )
        ctx = browser.new_context(accept_downloads=True, viewport={"width": 1600, "height": 900})
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())

        print("=" * 62)
        print("  eraPower Service Data Sync")
        print(f"  Stores: {store_codes} | Range: {start_str} -> {end_str}")
        print("=" * 62)

        era.login(page)
        aa_state = {"fetched": False}
        for sc in store_codes:
            try:
                fetch_store_csvs(page, sc, start_str, end_str, week_start_str, out_dir, aa_state=aa_state)
            except Exception as e:
                print(f"  ✗ Error fetching store {sc}: {e}", flush=True)
                try:
                    page.goto(era.BASE_URL, wait_until="domcontentloaded", timeout=30000)
                    time.sleep(1.0)
                except Exception:
                    pass
        browser.close()


# ── CSV PARSING & ABSee REPORT BUILDERS ───────────────────────────────────────

def parse_store_raw(store_code: str, out_dir: Path, ro_reviews_by_dealer=None):
    meta = STORE_META[store_code]
    loc_name = meta["name"]
    dealer_id = meta["dealerId"]

    # 1. RO Time Report
    _, rt_rows = read_csv_rows(out_dir / f"{store_code}_ro_time.csv")
    ro_time = []
    tech_rates = {}
    for r in rt_rows:
        if len(r) < 16:
            continue
        dt_str = r[0].strip()
        ro_no = r[2].strip()
        if not ro_no or dt_str == "02/08/1968":
            continue
        rate = parse_float(r[13])
        tech_no = r[5].strip()
        tech_name = r[15].strip() or f"Tech {tech_no}"
        if rate > 0 and tech_no:
            tech_rates[tech_no] = rate
        ro_time.append({
            "date": dt_str,
            "date_obj": parse_era_date(dt_str),
            "team": r[1].strip(),
            "ro": ro_no,
            "job": r[3].strip(),
            "cwi": (r[4].strip() or "C")[0].upper(),
            "tech_no": tech_no,
            "tech_name": tech_name,
            "op_code": r[6].strip(),
            "sold_hrs": parse_float(r[7]),
            "elapsed_hrs": parse_float(r[10]),
            "clock_hrs": parse_float(r[11]),
            "gained_hrs": parse_float(r[12]),
            "rate": rate,
            "cost": parse_float(r[14]),
            "location": loc_name,
            "dealer_id": dealer_id,
        })

    # 2. ERO Non-Prod
    _, np_rows = read_csv_rows(out_dir / f"{store_code}_ero_nonprod.csv")
    ero_nonprod = []
    for r in np_rows:
        if len(r) < 9:
            continue
        tech_no = r[1].strip()
        if not tech_no:
            continue
        hrs = compute_duration_hours(r[4], r[5])
        rate = tech_rates.get(tech_no, 40.0)
        ero_nonprod.append({
            "date": r[0].strip(),
            "tech_no": tech_no,
            "tech_name": r[2].strip(),
            "category": r[6].strip(),
            "team": r[7].strip(),
            "description": (r[8].strip() or "OTHER").upper(),
            "hours": hrs,
            "dollars": round(hrs * rate, 2),
            "location": loc_name,
            "dealer_id": dealer_id,
        })

    # 3. Tech Available Hours
    _, avail_rows = read_csv_rows(out_dir / f"{store_code}_tech_avail_hrs.csv")
    tech_avail = {}
    for r in avail_rows:
        if len(r) < 10:
            continue
        tech_no = r[0].strip()
        if not tech_no:
            continue
        weekly_hrs = sum(parse_float(r[i]) for i in range(2, 9))
        eff_alloc = parse_float(r[9], 100.0)
        tech_avail[tech_no] = {
            "tech_no": tech_no,
            "tech_name": r[1].strip(),
            "weekly_hrs": weekly_hrs,
            "allocation": eff_alloc,
            "location": loc_name,
            "dealer_id": dealer_id,
        }

    # 4. Open ROs
    _, oro_rows = read_csv_rows(out_dir / f"{store_code}_open_ro.csv")
    open_ros = []
    for r in oro_rows:
        if len(r) < 13:
            continue
        ro_no = r[3].strip()
        if not ro_no:
            continue
        open_ros.append({
            "dept_code": r[0].strip(),
            "department": DEPT_CODE_MAP.get(r[0].strip(), r[0].strip() or "SERVICE"),
            "make_code": r[1].strip(),
            "make": MAKE_CODE_MAP.get(r[1].strip(), r[1].strip()),
            "advisor_no": r[2].strip(),
            "ro_no": ro_no,
            "customer_name": r[4].strip(),
            "rego": r[5].strip(),
            "carline": r[6].strip(),
            "tag": r[7].strip(),
            "ro_date": r[8].strip(),
            "ro_date_obj": parse_era_date(r[8].strip()),
            "promised_date": r[9].strip(),
            "promised_time": r[10].strip(),
            "customer_id": r[11].strip(),
            "invoice_date": r[12].strip(),
            "location": loc_name,
            "dealer_id": dealer_id,
        })

    # 5. Advisor Performance (ALL, C, W, I)
    adv_perf = {}
    for cat in ("ALL", "C", "W", "I"):
        _, arows = read_csv_rows(out_dir / f"{store_code}_adv_perf_{cat}.csv")
        parsed = []
        for r in arows:
            if len(r) < 13:
                continue
            adv = r[0].strip()
            if not adv or adv.startswith("***"):
                continue
            lab_sale = parse_float(r[3])
            lab_gp_pct = parse_float(r[4])
            part_sale = parse_float(r[6])
            part_gp_pct = parse_float(r[7])
            sublet = parse_float(r[9])
            supplies = parse_float(r[10])
            discount = parse_float(r[11])
            lbr_dis = parse_float(r[12])
            parsed.append({
                "advisor": adv,
                "make_code": r[1].strip(),
                "count": parse_int(r[2]),
                "labour_sale": lab_sale,
                "labour_gp_pct": lab_gp_pct,
                "labour_gp": round(lab_sale * (lab_gp_pct / 100.0), 2),
                "part_sale": part_sale,
                "part_gp_pct": part_gp_pct,
                "part_gp": round(part_sale * (part_gp_pct / 100.0), 2),
                "sublet": sublet,
                "supplies": supplies,
                "discount": discount,
                "lbr_dis": lbr_dis,
                "location": loc_name,
                "dealer_id": dealer_id,
            })
        adv_perf[cat] = parsed

    # 6. Activity Analysis Category Breakdown
    _, aacat_rows = read_csv_rows(out_dir / f"{store_code}_aa_category.csv")
    aa_category = {}
    for r in aacat_rows:
        if len(r) < 4:
            continue
        cat_name = r[0].strip()
        val_type = r[1].strip().lower()
        amt = parse_float(r[2])
        if cat_name not in aa_category:
            aa_category[cat_name] = {"sale": 0.0, "cost": 0.0, "gp": 0.0}
        if val_type == "sale":
            aa_category[cat_name]["sale"] = amt
        elif val_type == "cost":
            aa_category[cat_name]["cost"] = amt
    for v in aa_category.values():
        v["gp"] = round(v["sale"] - v["cost"], 2)

    # 7. Activity Analysis RO-Detail
    _, aaro_rows = read_csv_rows(out_dir / f"{store_code}_aa_ro_detail.csv")
    aa_ro_detail = []
    for r in aaro_rows:
        if len(r) < 6:
            continue
        ro_no = r[0].strip()
        if not ro_no:
            continue
        dt_s = r[2].strip()
        aa_ro_detail.append({
            "ro_no": ro_no,
            "type": r[1].strip(),
            "date": dt_s,
            "date_obj": parse_era_date(dt_s),
            "sale": parse_float(r[3]),
            "cost": parse_float(r[4]),
            "gross": parse_float(r[5]),
            "gross_pct": parse_float(r[6]) if len(r) > 6 else 0.0,
        })

    # 8. RO Edit Listing (Accounting)
    _, edit_rows = read_csv_rows(out_dir / f"{store_code}_ro_edit_acct.csv")
    ro_edit_acct = []
    for r in edit_rows:
        if len(r) < 9:
            continue
        inv_no = r[1].strip()
        if not inv_no:
            continue
        m_ro = re.search(r"(\d+)$", inv_no)
        ro_edit_acct.append({
            "wk_stn": r[0].strip(),
            "invoice_no": inv_no,
            "ro_no": m_ro.group(1) if m_ro else inv_no,
            "invoice_date": r[2].strip(),
            "total": parse_float(r[3]),
            "customer": r[4].strip(),
            "cust_no": r[5].strip(),
            "payment_method": r[6].strip(),
            "acct_no": r[8].strip(),
        })

    # 9. RO Review Cache (JSON + MongoDB merged)
    ro_reviews = {}
    if ro_reviews_by_dealer and dealer_id in ro_reviews_by_dealer:
        ro_reviews.update(ro_reviews_by_dealer[dealer_id])
    c_path = out_dir / f"{store_code}_ro_review_cache.json"
    if c_path.exists():
        try:
            for k, v in json.loads(c_path.read_text(encoding="utf-8")).items():
                ro_reviews[str(k)] = v
        except Exception:
            pass

    advisor_name_map = {}
    for rev in ro_reviews.values():
        ano = str(rev.get("advNo") or "").strip()
        anm = str(rev.get("advName") or "").strip()
        if ano and anm:
            advisor_name_map[ano] = anm

    return {
        "store_code": store_code,
        "dealer_id": dealer_id,
        "location": loc_name,
        "ro_time": ro_time,
        "ero_nonprod": ero_nonprod,
        "tech_avail": tech_avail,
        "open_ros": open_ros,
        "adv_perf": adv_perf,
        "aa_category": aa_category,
        "aa_ro_detail": aa_ro_detail,
        "ro_edit_acct": ro_edit_acct,
        "ro_reviews": ro_reviews,
        "advisor_name_map": advisor_name_map,
    }


def parse_activity_analysis(out_dir: Path):
    _, rows = read_csv_rows(out_dir / "activity_analysis.csv")
    out = {}
    for r in rows:
        if len(r) < 7:
            continue
        m = re.search(r"(\d+)", r[0].strip())
        if not m:
            continue
        sc = m.group(1).zfill(2)
        out[sc] = {
            "store_code": sc,
            "store": r[2].strip(),
            "docs": parse_int(r[3]),
            "total_sales": parse_float(r[4]),
            "total_cost": parse_float(r[5]),
            "total_gross": parse_float(r[6]),
        }
    return out


def load_tech_classifications():
    """Load known technician classifications from static tech-wip.json if present."""
    candidates = [
        ROOT_DIR / "src" / "data" / "tech-wip.json",
        ROOT_DIR.parent / "src" / "data" / "tech-wip.json",
        ROOT_DIR / "absee-BE" / "src" / "data" / "tech-wip.json",
    ]
    path = next((p for p in candidates if p.exists()), None)
    mapping = {}
    if not path:
        return mapping
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for t in data.get("technicians", []):
            tno = str(t.get("techNo") or "").strip()
            cls = t.get("classification")
            if tno and cls:
                mapping[tno] = cls
                mapping[tno.lstrip("0") or tno] = cls
    except Exception:
        pass
    return mapping


def get_prev_period_label(end_dt: date) -> str:
    first_of_month = date(end_dt.year, end_dt.month, 1)
    prev_last = first_of_month - timedelta(days=1)
    return prev_last.strftime("%b %Y")


def _load_static_wip_baseline(period_label: str):
    """Load baseline closing WIP hours per (dealerId, techNo) from static tech-wip.json if period matches."""
    candidates = [
        ROOT_DIR / "src" / "data" / "tech-wip.json",
        ROOT_DIR.parent / "src" / "data" / "tech-wip.json",
        ROOT_DIR / "absee-BE" / "src" / "data" / "tech-wip.json",
    ]
    path = next((p for p in candidates if p.exists()), None)
    baseline = {}
    if not path:
        return baseline
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if str(data.get("period") or "").strip().lower() != period_label.strip().lower():
            return baseline
        for t in data.get("technicians", []):
            loc = str(t.get("location") or "")
            did = 785 if "Cranbourne" in loc else 794
            tno = str(t.get("techNo") or "").strip()
            if tno:
                baseline[(did, tno)] = float(t.get("closeWipHours", 0.0))
    except Exception:
        pass
    return baseline


def load_prev_wip_map(prev_period: str):
    """Fetch previous period's closing WIP hours per (dealerId, techNo) from MongoDB, falling back to static baseline if incomplete."""
    out = {}
    try:
        mongo_uri = load_env_mongo_uri()
        client = MongoClient(mongo_uri, serverSelectionTimeoutMS=8000)
        db = client.get_default_database()
        for doc in db.wip_snapshots.find({"period": prev_period}):
            out[(int(doc["dealerId"]), str(doc["techNo"]))] = float(doc.get("closeWipHours", 0.0))
        client.close()
    except Exception:
        pass

    baseline = _load_static_wip_baseline(prev_period)
    if baseline:
        by_dealer_base = defaultdict(float)
        by_dealer_db = defaultdict(float)
        for (did, _), val in baseline.items():
            by_dealer_base[did] += val
        for (did, _), val in out.items():
            by_dealer_db[did] += val
        for did, base_sum in by_dealer_base.items():
            if by_dealer_db.get(did, 0.0) < 0.5 * base_sum:
                for (b_did, tno), b_val in baseline.items():
                    if b_did == did:
                        out[(b_did, tno)] = max(out.get((b_did, tno), 0.0), b_val)
    return out


# ── REPORT PAYLOAD GENERATORS ─────────────────────────────────────────────────

def build_non_prod(stores_data, period_label, tech_classes=None):
    tech_classes = tech_classes or {}
    all_entries = [e for s in stores_data for e in s["ero_nonprod"]]
    by_code_hrs = defaultdict(float)
    by_code_dlr = defaultdict(float)
    by_loc_hrs = defaultdict(lambda: defaultdict(float))
    by_loc_dlr = defaultdict(lambda: defaultdict(float))
    by_tech = {}

    def bucket(desc):
        d = desc.upper()
        if "CLEAN" in d:
            return "cleaning"
        if "TRAIN" in d:
            return "training"
        if "ROAD" in d:
            return "roadTest"
        if "OFFICE" in d:
            return "office"
        return "ss"

    for e in all_entries:
        desc = e["description"]
        b = bucket(desc)
        loc = e["location"]
        hrs = e["hours"]
        dlr = e["dollars"]
        by_code_hrs[desc] += hrs
        by_code_dlr[desc] += dlr
        by_loc_hrs[loc][b] += hrs
        by_loc_hrs[loc]["total"] += hrs
        by_loc_dlr[loc][b] += dlr
        by_loc_dlr[loc]["total"] += dlr
        tk = (e["tech_no"], loc)
        if tk not in by_tech:
            by_tech[tk] = {
                "id": e["tech_no"],
                "name": e["tech_name"],
                "location": loc,
                "classification": tech_classes.get(e["tech_no"], tech_classes.get(e["tech_no"].lstrip("0"), "Technician")),
                "allocation": "100%",
                "hours": {"cleaning": 0.0, "training": 0.0, "roadTest": 0.0, "office": 0.0, "ss": 0.0, "total": 0.0},
                "dollars": {"cleaning": 0.0, "training": 0.0, "roadTest": 0.0, "office": 0.0, "ss": 0.0, "total": 0.0},
            }
        by_tech[tk]["hours"][b] = round(by_tech[tk]["hours"][b] + hrs, 2)
        by_tech[tk]["hours"]["total"] = round(by_tech[tk]["hours"]["total"] + hrs, 2)
        by_tech[tk]["dollars"][b] = round(by_tech[tk]["dollars"][b] + dlr, 2)
        by_tech[tk]["dollars"]["total"] = round(by_tech[tk]["dollars"]["total"] + dlr, 2)

    tot_hrs = sum(by_code_hrs.values())
    tot_dlr = sum(by_code_dlr.values())

    hours_pie = []
    for idx, (code, val) in enumerate(sorted(by_code_hrs.items(), key=lambda x: -x[1])):
        c, dc = PIE_PALETTE[idx % len(PIE_PALETTE)]
        pct = f"{(val / tot_hrs * 100):.1f}%" if tot_hrs > 0 else "0.0%"
        hours_pie.append({"name": code, "value": round(val, 2), "formatted": f"{val:.2f}", "percentage": pct, "color": c, "darkColor": dc})

    dollars_pie = []
    for idx, (code, val) in enumerate(sorted(by_code_dlr.items(), key=lambda x: -x[1])):
        c, dc = PIE_PALETTE[idx % len(PIE_PALETTE)]
        pct = f"{(val / tot_dlr * 100):.1f}%" if tot_dlr > 0 else "0.0%"
        dollars_pie.append({"name": code, "value": round(val, 2), "formatted": f"$ {val:,.2f}", "percentage": pct, "color": c, "darkColor": dc})

    def make_table(src_map):
        rows = []
        tot = {"location": "Total", "cleaning": 0.0, "training": 0.0, "roadTest": 0.0, "office": 0.0, "ss": 0.0, "total": 0.0, "isTotal": True}
        for s in stores_data:
            loc = s["location"]
            d = src_map[loc]
            row = {"location": loc, **{k: round(d[k], 2) for k in ("cleaning", "training", "roadTest", "office", "ss", "total")}}
            rows.append(row)
            for k in ("cleaning", "training", "roadTest", "office", "ss", "total"):
                tot[k] = round(tot[k] + row[k], 2)
        rows.append(tot)
        return rows

    return {
        "report": "Non-Productive Analysis",
        "period": f"Current Report: {period_label}",
        "hoursPie": hours_pie,
        "dollarsPie": dollars_pie,
        "tableHours": make_table(by_loc_hrs),
        "tableDollars": make_table(by_loc_dlr),
        "techDetails": sorted(by_tech.values(), key=lambda x: x["name"]),
    }


def build_tech_wip(stores_data, period_label, prev_wip_map=None, tech_classes=None):
    prev_wip_map = prev_wip_map or {}
    tech_classes = tech_classes or {}
    tech_rows = []
    dealerships = []
    for s in stores_data:
        open_ro_set = {r["ro_no"] for r in s["open_ros"]}
        ro_reviews = s.get("ro_reviews", {})
        tech_names = {}
        tech_rates = {}
        for rt in s["ro_time"]:
            tno = rt["tech_no"]
            if tno:
                tech_names[tno] = rt["tech_name"]
                if rt["rate"] > 0:
                    tech_rates[tno] = rt["rate"]
        for tno, av in s["tech_avail"].items():
            if tno not in tech_names and av.get("tech_name"):
                tech_names[tno] = av["tech_name"]

        by_tech = {}

        def _ensure_tech(tno):
            if tno not in by_tech:
                open_wip = round(prev_wip_map.get((s["dealer_id"], tno), 0.0), 2)
                by_tech[tno] = {
                    "techNo": tno,
                    "techName": tech_names.get(tno, f"Tech {tno}"),
                    "location": s["location"],
                    "classification": tech_classes.get(tno, tech_classes.get(tno.lstrip("0"), "Technician")),
                    "allocation": int(s["tech_avail"].get(tno, {}).get("allocation", 100)),
                    "openWipHours": open_wip,
                    "closeWipHours": 0.0,
                    "change": 0.0,
                    "closeWipDollars": 0.0,
                    "unappHours": 0.0,
                    "unappDollars": 0.0,
                }
            return by_tech[tno]

        # Seed with MTD RO Time for fallback WIP on non-reviewed Open ROs
        for rt in s["ro_time"]:
            tno = rt["tech_no"]
            rec = _ensure_tech(tno)
            has_rev_tech_hrs = bool((ro_reviews.get(rt["ro"]) or {}).get("techHours"))
            if rt["ro"] in open_ro_set and not has_rev_tech_hrs:
                rec["closeWipHours"] += rt["clock_hrs"]
                rec["closeWipDollars"] += rt["cost"]

        # Add full multi-month Open RO WIP hours from RO Review cache
        for ro_no in open_ro_set:
            rev = ro_reviews.get(ro_no)
            if not rev:
                continue
            for tno, hrs in (rev.get("techHours") or {}).items():
                if hrs <= 0:
                    continue
                rec = _ensure_tech(tno)
                rate = tech_rates.get(tno, 40.0)
                rec["closeWipHours"] += hrs
                rec["closeWipDollars"] += hrs * rate

        loc_techs = []
        for t in by_tech.values():
            t["closeWipHours"] = round(t["closeWipHours"], 2)
            t["change"] = round(t["closeWipHours"] - t["openWipHours"], 2)
            t["closeWipDollars"] = round(t["closeWipDollars"], 2)
            t["unappHours"] = round(t["unappHours"], 2)
            t["unappDollars"] = round(t["unappDollars"], 2)
            loc_techs.append(t)
        tech_rows.extend(loc_techs)

        dealerships.append({
            "name": s["location"],
            "openWipHours": round(sum(t["openWipHours"] for t in loc_techs), 2),
            "closeWipHours": round(sum(t["closeWipHours"] for t in loc_techs), 2),
            "change": round(sum(t["change"] for t in loc_techs), 2),
            "closeWipDollars": round(sum(t["closeWipDollars"] for t in loc_techs), 2),
            "unappHours": round(sum(t["unappHours"] for t in loc_techs), 2),
            "unappDollars": round(sum(t["unappDollars"] for t in loc_techs), 2),
        })

    tech_rows.sort(key=lambda x: (int(x["techNo"]) if str(x["techNo"]).isdigit() else 999999, str(x["techNo"])))
    chart_data = [
        {"techName": t["techName"], "closeWipDollars": t["closeWipDollars"], "closeWipHours": t["closeWipHours"]}
        for t in tech_rows
    ]
    totals = {
        "openWipHours": round(sum(d["openWipHours"] for d in dealerships), 2),
        "closeWipHours": round(sum(d["closeWipHours"] for d in dealerships), 2),
        "change": round(sum(d["change"] for d in dealerships), 2),
        "closeWipDollars": round(sum(d["closeWipDollars"] for d in dealerships), 2),
        "unappHours": round(sum(d["unappHours"] for d in dealerships), 2),
        "unappDollars": round(sum(d["unappDollars"] for d in dealerships), 2),
    }
    return {
        "report": "Tech WIP Hours",
        "period": period_label,
        "selectedPeriod": period_label,
        "chartData": chart_data,
        "technicians": tech_rows,
        "dealerships": dealerships,
        "totals": totals,
    }


def _compute_tech_perf_slice(stores_data, wip_change_map, tech_classes, slice_days, date_filter=None):
    weeks_factor = max(0.2, slice_days / 5.0)
    data_rows = []
    ct1_rows = []
    ct2_rows = []
    summaries = []

    for s in stores_data:
        loc = s["location"]
        open_ro_set = {o["ro_no"] for o in s["open_ros"]}

        # Store-wide MTD labour rates (since Advisor Performance is MTD)
        adv_lab_sales = sum(a["labour_sale"] for a in s["adv_perf"]["ALL"])
        adv_lab_gp = sum(a["labour_gp"] for a in s["adv_perf"]["ALL"])
        total_sold_store = sum(rt["sold_hrs"] for rt in s["ro_time"])
        eff_sell_rate = (adv_lab_sales / total_sold_store) if total_sold_store > 0 else 155.0
        gp_ratio = (adv_lab_gp / adv_lab_sales) if adv_lab_sales > 0 else 0.75

        c_distinct = (
            s["adv_perf"]["C"] != s["adv_perf"]["ALL"]
            or s["adv_perf"]["W"] != s["adv_perf"]["ALL"]
        )
        cat_rates = {}
        for c_code in ("C", "I", "W"):
            c_sold = sum(rt["sold_hrs"] for rt in s["ro_time"] if rt["cwi"] == c_code)
            c_sales = sum(a["labour_sale"] for a in s["adv_perf"][c_code])
            if c_distinct and c_sold > 0 and c_sales > 0:
                cat_rates[c_code] = c_sales / c_sold
            else:
                cat_rates[c_code] = eff_sell_rate

        np_by_tech = defaultdict(float)
        for e in s["ero_nonprod"]:
            if date_filter is not None and parse_era_date(e["date"]) != date_filter:
                continue
            np_by_tech[e["tech_no"]] += e["hours"]

        tech_agg = {}
        for rt in s["ro_time"]:
            if date_filter is not None and rt["date_obj"] != date_filter:
                continue
            if rt["ro"] in open_ro_set and rt["sold_hrs"] == 0:
                continue
            tno = rt["tech_no"]
            if tno not in tech_agg:
                tech_agg[tno] = {
                    "name": rt["tech_name"],
                    "sold": 0.0,
                    "sold_by_cwi": {"C": 0.0, "I": 0.0, "W": 0.0},
                    "clock": 0.0,
                    "cost": 0.0,
                    "ros": set(),
                }
            cwi_key = rt["cwi"] if rt["cwi"] in ("C", "I", "W") else "C"
            tech_agg[tno]["sold"] += rt["sold_hrs"]
            tech_agg[tno]["sold_by_cwi"][cwi_key] += rt["sold_hrs"]
            tech_agg[tno]["clock"] += rt["clock_hrs"]
            tech_agg[tno]["cost"] += rt["cost"]
            tech_agg[tno]["ros"].add(rt["ro"])

        for tno, av in s["tech_avail"].items():
            if tno not in tech_agg:
                tech_agg[tno] = {
                    "name": av["tech_name"],
                    "sold": 0.0,
                    "sold_by_cwi": {"C": 0.0, "I": 0.0, "W": 0.0},
                    "clock": 0.0,
                    "cost": 0.0,
                    "ros": set(),
                }

        loc_tot = defaultdict(float)
        loc_docs = 0
        loc_count = 0

        for tno, agg in sorted(tech_agg.items(), key=lambda x: x[0]):
            av = s["tech_avail"].get(tno, {})
            alloc_pct = av.get("allocation", 100.0)
            clock_hrs = round(agg["clock"], 2)
            sold_hrs = round(agg["sold"], 2)
            non_prod = round(np_by_tech.get(tno, 0.0), 2)
            wip_chg = round(wip_change_map.get((loc, tno), 0.0), 2) if date_filter is None else 0.0
            attend_hrs = round(clock_hrs + non_prod + wip_chg, 2) if (clock_hrs > 0 or non_prod > 0) else 0.0
            avail_hrs = round(attend_hrs - wip_chg, 2) if (clock_hrs > 0 or non_prod > 0) else 0.0
            unapp_hrs = round(avail_hrs - clock_hrs - non_prod, 2) if (clock_hrs > 0 or non_prod > 0) else 0.0
            lab_sales = round(sum(agg["sold_by_cwi"][c] * cat_rates[c] for c in ("C", "I", "W")), 2)
            lab_cost = round(agg["cost"], 2)
            lab_gp = round(lab_sales - lab_cost, 2) if lab_cost > 0 else round(lab_sales * gp_ratio, 2)
            lab_gp_pct = (lab_gp / lab_sales) if lab_sales > 0 else 0.0
            docs = len(agg["ros"])
            cls_name = tech_classes.get(tno, tech_classes.get(tno.lstrip("0"), "Technician"))

            prod = (clock_hrs / avail_hrs) if avail_hrs > 0 else 0.0
            eff = (sold_hrs / clock_hrs) if clock_hrs > 0 else 0.0
            chg_eff = (sold_hrs / avail_hrs) if avail_hrs > 0 else 0.0

            loc_count += 1
            loc_docs += docs
            loc_tot["attend"] += attend_hrs
            loc_tot["wip"] += wip_chg
            loc_tot["avail"] += avail_hrs
            loc_tot["sold"] += sold_hrs
            loc_tot["clock"] += clock_hrs
            loc_tot["nonprod"] += non_prod
            loc_tot["unapp"] += unapp_hrs
            loc_tot["sales"] += lab_sales
            loc_tot["gp"] += lab_gp

            ct1_rows.append({
                "c": [
                    {"v": agg["name"]},
                    {"v": round(prod, 4), "f": f"{prod*100:.2f} %"},
                    {"v": round(eff, 4), "f": f"{eff*100:.2f} %"},
                    {"v": round(chg_eff, 4), "f": f"{chg_eff*100:.2f} %"},
                ]
            })
            ct2_rows.append({
                "c": [
                    {"v": agg["name"]},
                    {"v": lab_sales, "f": f"$ {lab_sales:,.2f}"},
                    {"v": lab_gp, "f": f"$ {lab_gp:,.2f}"},
                ]
            })
            data_rows.append({
                "c": [
                    {"v": int(tno) if tno.isdigit() else tno, "f": tno},
                    {"v": agg["name"], "p": ""},
                    {"v": loc},
                    {"v": cls_name},
                    {"v": alloc_pct / 100.0, "f": f"{alloc_pct:.0f}%"},
                    {"v": attend_hrs, "p": ""},
                    {"v": wip_chg},
                    {"v": avail_hrs},
                    {"v": sold_hrs},
                    {"v": clock_hrs},
                    {"v": non_prod},
                    {"v": unapp_hrs},
                    {"v": lab_sales, "f": f"$ {lab_sales:,.2f}"},
                    {"v": lab_gp, "f": f"$ {lab_gp:,.2f}"},
                    {"v": round(lab_gp_pct, 4), "f": f"{lab_gp_pct*100:.2f} %"},
                    {"v": docs},
                    {"v": round(prod, 4), "f": f"{prod*100:.2f} %"},
                    {"v": round(eff, 4), "f": f"{eff*100:.2f} %"},
                    {"v": round(chg_eff, 4), "f": f"{chg_eff*100:.2f} %"},
                    {"v": 0, "f": "-"},
                ]
            })

        s_prod = round((loc_tot["clock"] / loc_tot["avail"] * 100), 2) if loc_tot["avail"] > 0 else 0.0
        s_eff = round((loc_tot["sold"] / loc_tot["clock"] * 100), 2) if loc_tot["clock"] > 0 else 0.0
        s_ceff = round((loc_tot["sold"] / loc_tot["avail"] * 100), 2) if loc_tot["avail"] > 0 else 0.0
        s_gpp = round((loc_tot["gp"] / loc_tot["sales"] * 100), 2) if loc_tot["sales"] > 0 else 0.0
        summaries.append({
            "location": loc,
            "techCount": loc_count,
            "attendHrs": round(loc_tot["attend"], 2),
            "wipChange": round(loc_tot["wip"], 2),
            "availHrs": round(loc_tot["avail"], 2),
            "soldHrs": round(loc_tot["sold"], 2),
            "clockHrs": round(loc_tot["clock"], 2),
            "nonProdHrs": round(loc_tot["nonprod"], 2),
            "unappHrs": round(loc_tot["unapp"], 2),
            "labourSales": round(loc_tot["sales"], 2),
            "labourGP": round(loc_tot["gp"], 2),
            "labGPPercent": s_gpp,
            "docs": loc_docs,
            "productivity": s_prod,
            "efficiency": s_eff,
            "chargeEff": s_ceff,
        })

    tot_techs = max(1, sum(x["techCount"] for x in summaries))
    totals = {
        "attendHrs": round(sum(x["attendHrs"] for x in summaries), 2),
        "wipChange": round(sum(x["wipChange"] for x in summaries), 2),
        "availHrs": round(sum(x["availHrs"] for x in summaries), 2),
        "soldHrs": round(sum(x["soldHrs"] for x in summaries), 2),
        "clockHrs": round(sum(x["clockHrs"] for x in summaries), 2),
        "nonProdHrs": round(sum(x["nonProdHrs"] for x in summaries), 2),
        "unappHrs": round(sum(x["unappHrs"] for x in summaries), 2),
        "labourSales": round(sum(x["labourSales"] for x in summaries), 2),
        "labourGP": round(sum(x["labourGP"] for x in summaries), 2),
        "docs": sum(x["docs"] for x in summaries),
    }
    totals["labGPPercent"] = round((totals["labourGP"] / totals["labourSales"] * 100), 2) if totals["labourSales"] > 0 else 0.0
    totals["productivity"] = round((totals["clockHrs"] / totals["availHrs"] * 100), 2) if totals["availHrs"] > 0 else 0.0
    totals["efficiency"] = round((totals["soldHrs"] / totals["clockHrs"] * 100), 2) if totals["clockHrs"] > 0 else 0.0
    totals["chargeEff"] = round((totals["soldHrs"] / totals["availHrs"] * 100), 2) if totals["availHrs"] > 0 else 0.0

    averages = {
        "attendHrs": round(totals["attendHrs"] / tot_techs, 2),
        "wipChange": round(totals["wipChange"] / tot_techs, 2),
        "availHrs": round(totals["availHrs"] / tot_techs, 2),
        "soldHrs": round(totals["soldHrs"] / tot_techs, 2),
        "clockHrs": round(totals["clockHrs"] / tot_techs, 2),
        "nonProdHrs": round(totals["nonProdHrs"] / tot_techs, 2),
        "unappHrs": round(totals["unappHrs"] / tot_techs, 2),
        "labourSales": round(totals["labourSales"] / tot_techs, 2),
        "labourGP": round(totals["labourGP"] / tot_techs, 2),
        "labGPPercent": totals["labGPPercent"],
    }

    return {
        "chartTable1": {
            "cols": [
                {"label": "Tech Name", "type": "string", "id": "tech_name"},
                {"label": "Productivity", "type": "number", "id": "productivity"},
                {"label": "Efficiency", "type": "number", "id": "efficiency"},
                {"label": "Charge Eff", "type": "number", "id": "charge_eff"},
            ],
            "rows": ct1_rows,
        },
        "chartTable2": {
            "cols": [
                {"label": "Tech Name", "type": "string", "id": "tech_name"},
                {"label": "Labour Sales", "type": "number", "id": "labour_sales"},
                {"label": "Labour GP", "type": "number", "id": "labour_gp"},
            ],
            "rows": ct2_rows,
        },
        "dataTable": {
            "cols": [
                {"label": "Tech No", "type": "number", "id": "tech_no"},
                {"label": "Tech Name", "type": "string", "id": "tech_name"},
                {"label": "Location", "type": "string", "id": "location"},
                {"label": "Classification", "type": "string", "id": "classification"},
                {"label": "Allocation", "type": "number", "id": "allocation"},
                {"label": "Attend Hrs", "type": "number", "id": "attend_hrs"},
                {"label": "WIP Change", "type": "number", "id": "wip_change"},
                {"label": "Avail Hrs", "type": "number", "id": "avail_hrs"},
                {"label": "Sold Hrs", "type": "number", "id": "sold_hrs"},
                {"label": "Clock Hrs", "type": "number", "id": "clock_hrs"},
                {"label": "Non Prod Hrs", "type": "number", "id": "non_prod_hrs"},
                {"label": "Un App Hrs", "type": "number", "id": "unapp_hrs"},
                {"label": "Labour Sales", "type": "number", "id": "labour_sales"},
                {"label": "Labour GP", "type": "number", "id": "labour_gp"},
                {"label": "Lab GP%", "type": "number", "id": "lab_gp_pct"},
                {"label": "Docs", "type": "number", "id": "docs"},
                {"label": "Productivity", "type": "number", "id": "productivity"},
                {"label": "Efficiency", "type": "number", "id": "efficiency"},
                {"label": "Charge Eff", "type": "number", "id": "charge_eff"},
                {"label": "Avail Hrs Adjust", "type": "number", "id": "avail_hrs_adjust"},
            ],
            "rows": data_rows,
        },
        "dealershipSummaries": summaries,
        "totals": totals,
        "averages": averages,
    }


def build_technician_performance(stores_data, period_label, workdays_count, wip_change_map=None, tech_classes=None):
    wip_change_map = wip_change_map or {}
    tech_classes = tech_classes or {}
    all_ro_dates = sorted({rt["date_obj"] for s in stores_data for rt in s["ro_time"] if rt["date_obj"]})
    trading_days = max(1, len([d for d in all_ro_dates if d.weekday() < 5])) if all_ro_dates else max(1, workdays_count)
    latest_dt = all_ro_dates[-1] if all_ro_dates else None

    mtd_payload = _compute_tech_perf_slice(stores_data, wip_change_map, tech_classes, slice_days=trading_days, date_filter=None)
    last_day_payload = None
    if latest_dt is not None:
        ld_slice = _compute_tech_perf_slice(stores_data, wip_change_map, tech_classes, slice_days=1, date_filter=latest_dt)
        last_day_payload = {"date": latest_dt.strftime("%d %b %Y"), **ld_slice}

    return {
        "report": "Technician Performance",
        "period": period_label,
        "alertMessage": "INCOMPLETE DMS ATTENDANCE CLOCKING",
        "idealProductivityTarget": 97.64,
        **mtd_payload,
        "lastDay": last_day_payload,
    }


def build_dept_labour(stores_data, period_label, tech_perf_payload):
    dealership = stores_data[0]["location"] if len(stores_data) == 1 else GROUP_DEALER_NAME
    cats = [("C", "Customer", "#3366cc"), ("I", "Internal", "#dc3912"), ("W", "Warranty", "#109618")]

    open_ro_by_store = {s["store_code"]: {o["ro_no"] for o in s["open_ros"]} for s in stores_data}

    def invoiced_rt(s):
        o_set = open_ro_by_store[s["store_code"]]
        return [rt for rt in s["ro_time"] if not (rt["ro"] in o_set and rt["sold_hrs"] == 0)]

    cat_stats = {}
    tot_invs = 0
    # Detect whether C/W/I Advisor Performance exports were distinct or fell back to ALL
    c_all_same = all(
        s["adv_perf"]["C"] == s["adv_perf"]["ALL"] and s["adv_perf"]["W"] == s["adv_perf"]["ALL"]
        for s in stores_data if s["adv_perf"]["ALL"]
    )
    all_invs = sum(a["count"] for s in stores_data for a in s["adv_perf"]["ALL"])
    all_lab_sale = sum(a["labour_sale"] for s in stores_data for a in s["adv_perf"]["ALL"])
    tot_sold_all = sum(rt["sold_hrs"] for s in stores_data for rt in invoiced_rt(s) if rt["cwi"] in ("C", "I", "W"))

    for code, name, color in cats:
        cost_hrs = sum(rt["clock_hrs"] for s in stores_data for rt in invoiced_rt(s) if rt["cwi"] == code)
        sold_hrs = sum(rt["sold_hrs"] for s in stores_data for rt in invoiced_rt(s) if rt["cwi"] == code)
        ro_cnt = len({rt["ro"] for s in stores_data for rt in invoiced_rt(s) if rt["cwi"] == code})
        if c_all_same and tot_sold_all > 0:
            share = sold_hrs / tot_sold_all
            no_inv = ro_cnt or round(all_invs * share)
            lab_sale = all_lab_sale * share
        else:
            no_inv = sum(a["count"] for s in stores_data for a in s["adv_perf"][code]) or ro_cnt
            lab_sale = sum(a["labour_sale"] for s in stores_data for a in s["adv_perf"][code])
        cat_stats[code] = {
            "name": name,
            "color": color,
            "noInv": no_inv,
            "costHrs": round(cost_hrs, 2),
            "soldHrs": round(sold_hrs, 2),
            "soldAmt": round(lab_sale, 2),
        }
        tot_invs += no_inv

    tot_cost_hrs = sum(v["costHrs"] for v in cat_stats.values())
    tot_sold_hrs = sum(v["soldHrs"] for v in cat_stats.values())
    tot_sold_amt = sum(v["soldAmt"] for v in cat_stats.values())

    category_table = []
    sales_mix = []
    rates_comparison = []
    lost_labour_gross = []

    for code, name, color in cats:
        st = cat_stats[code]
        mix_pct = round((st["soldAmt"] / tot_sold_amt * 100), 2) if tot_sold_amt > 0 else 0.0
        eff_rate = round((st["soldAmt"] / st["soldHrs"]), 2) if st["soldHrs"] > 0 else 0.0
        rcvy_rate = round((st["soldAmt"] / st["costHrs"]), 2) if st["costHrs"] > 0 else 0.0
        eff_pct = round((st["soldHrs"] / st["costHrs"] * 100), 2) if st["costHrs"] > 0 else 0.0
        hrs_per_inv = round((st["soldHrs"] / st["noInv"]), 2) if st["noInv"] > 0 else 0.0
        lab_per_inv = round((st["soldAmt"] / st["noInv"]), 2) if st["noInv"] > 0 else 0.0
        lost = round(max(0.0, (st["costHrs"] - st["soldHrs"]) * eff_rate), 2) if st["costHrs"] > st["soldHrs"] else 0.0

        sales_mix.append({"category": name, "percent": round(mix_pct, 1), "color": color})
        rates_comparison.append({"category": name, "effRate": eff_rate, "sellRate": rcvy_rate})
        if lost > 0:
            lost_labour_gross.append({"category": name, "amount": lost, "color": color})

        category_table.append({
            "category": name,
            "noInv": st["noInv"],
            "salesMix": f"{mix_pct:.2f}%",
            "invCostHours": st["costHrs"],
            "invSoldHours": st["soldHrs"],
            "invSoldAmt": st["soldAmt"],
            "hrsSoldPerInv": hrs_per_inv,
            "labPerInv": lab_per_inv,
            "effLabRate": eff_rate,
            "stdLabRate": eff_rate,
            "labRcvyRate": rcvy_rate,
            "efficiency": f"{eff_pct:.2f}%",
            "lostLabGross": lost,
        })

    tot_eff_rate = round((tot_sold_amt / tot_sold_hrs), 2) if tot_sold_hrs > 0 else 0.0
    tot_rcvy_rate = round((tot_sold_amt / tot_cost_hrs), 2) if tot_cost_hrs > 0 else 0.0
    tot_eff_pct = round((tot_sold_hrs / tot_cost_hrs * 100), 2) if tot_cost_hrs > 0 else 0.0
    rates_comparison.append({"category": "Total", "effRate": tot_eff_rate, "sellRate": tot_rcvy_rate})

    category_totals = {
        "category": "Total",
        "noInv": tot_invs,
        "salesMix": "100%",
        "invCostHours": round(tot_cost_hrs, 2),
        "invSoldHours": round(tot_sold_hrs, 2),
        "invSoldAmt": round(tot_sold_amt, 2),
        "hrsSoldPerInv": round(tot_sold_hrs / tot_invs, 2) if tot_invs > 0 else 0.0,
        "labPerInv": round(tot_sold_amt / tot_invs, 2) if tot_invs > 0 else 0.0,
        "effLabRate": tot_eff_rate,
        "stdLabRate": 0,
        "labRcvyRate": tot_rcvy_rate,
        "efficiency": f"{tot_eff_pct:.2f}%",
        "lostLabGross": round(sum(x["lostLabGross"] for x in category_table), 2),
    }

    # Detailed breakdown by (category, team)
    by_team = defaultdict(lambda: {"ros": set(), "cost": 0.0, "sold": 0.0})
    for s in stores_data:
        for rt in invoiced_rt(s):
            cwi = rt["cwi"] if rt["cwi"] in ("C", "I", "W") else "C"
            cat_name = {"C": "Customer", "I": "Internal", "W": "Warranty"}[cwi]
            dept_name = DEPT_CODE_MAP.get(rt["team"], rt["team"] or "SERVICE")
            k = (cat_name, dept_name)
            by_team[k]["ros"].add(rt["ro"])
            by_team[k]["cost"] += rt["clock_hrs"]
            by_team[k]["sold"] += rt["sold_hrs"]

    detailed_types = []
    for (cat_name, dept_name), vals in sorted(by_team.items()):
        n_inv = len(vals["ros"])
        ro_cost = round(vals["cost"], 2)
        ro_sold = round(vals["sold"], 2)
        cat_row = next((c for c in category_table if c["category"] == cat_name), None)
        rate = cat_row["effLabRate"] if cat_row and cat_row["effLabRate"] > 0 else tot_eff_rate
        sold_amt = round(ro_sold * rate, 2)
        eff_pct = round((ro_sold / ro_cost * 100), 2) if ro_cost > 0 else 0.0
        rcvy = round((sold_amt / ro_cost), 2) if ro_cost > 0 else 0.0
        lost = round(max(0.0, (ro_cost - ro_sold) * rate), 2) if ro_cost > ro_sold else 0.0
        detailed_types.append({
            "category": cat_name,
            "saleType": dept_name,
            "noInv": n_inv,
            "salesMix": f"{(sold_amt / max(1.0, tot_sold_amt) * 100):.2f}%",
            "roCost": ro_cost,
            "roSold": ro_sold,
            "roSoldAmt": sold_amt,
            "hrsPerInv": round(ro_sold / max(1, n_inv), 2),
            "labPerInv": round(sold_amt / max(1, n_inv), 2),
            "effRate": rate,
            "stdRate": rate,
            "rcvyRate": rcvy,
            "effPct": f"{eff_pct:.2f}%",
            "lostGross": lost,
        })

    tp_tot = tech_perf_payload.get("totals", {})
    avail_hrs = tp_tot.get("availHrs", 0.0)
    tech_cnt = max(1, sum(x["techCount"] for x in tech_perf_payload.get("dealershipSummaries", [])))
    wip_dlr = sum(rt["cost"] for s in stores_data for rt in s["ro_time"] if rt["ro"] in {o["ro_no"] for o in s["open_ros"]})

    return {
        "report": "Dept Labour Performance",
        "period": f"Current Report: {period_label}",
        "dealership": dealership,
        "salesMix": sales_mix,
        "ratesComparison": rates_comparison,
        "lostLabourGross": lost_labour_gross,
        "sidebarKPIs": {
            "wipDollars": round(wip_dlr, 2),
            "deptAvailHrs": round(avail_hrs, 2),
            "deptChargeEffPercent": tp_tot.get("chargeEff", 0.0),
            "deptRecRate": tot_rcvy_rate,
            "totalRos": tot_invs,
            "noRosPerTech": round(tot_invs / tech_cnt),
            "noRosPerFte": round(tot_invs / tech_cnt),
        },
        "categoryTable": category_table,
        "categoryTotals": category_totals,
        "detailedTypes": detailed_types,
    }


def _age_bucket(days):
    if days <= 30:
        return "current", "CURRENT"
    if days <= 60:
        return "age31_60", "31-60"
    if days <= 90:
        return "age61_90", "61-90"
    if days <= 120:
        return "age91_120", "91-120"
    return "over120", ">120"


def build_open_ro(stores_data, period_label, ref_date: date):
    # Index RO Time costs & hours per (store_code, ro_no)
    ro_metrics = defaultdict(lambda: {"c_cost": 0.0, "w_cost": 0.0, "i_cost": 0.0, "c_hrs": 0.0, "w_hrs": 0.0, "i_hrs": 0.0, "last_clock": None})
    for s in stores_data:
        for rt in s["ro_time"]:
            k = (s["store_code"], rt["ro"])
            cwi = rt["cwi"]
            if cwi == "W":
                ro_metrics[k]["w_cost"] += rt["cost"]
                ro_metrics[k]["w_hrs"] += rt["clock_hrs"]
            elif cwi == "I":
                ro_metrics[k]["i_cost"] += rt["cost"]
                ro_metrics[k]["i_hrs"] += rt["clock_hrs"]
            else:
                ro_metrics[k]["c_cost"] += rt["cost"]
                ro_metrics[k]["c_hrs"] += rt["clock_hrs"]
            if rt["date_obj"] and (ro_metrics[k]["last_clock"] is None or rt["date_obj"] > ro_metrics[k]["last_clock"]):
                ro_metrics[k]["last_clock"] = rt["date_obj"]

    data_table = []
    cnt_rows = []
    rev_rows = []
    hrs_rows = []
    cost_rows = []

    buckets = ("current", "age31_60", "age61_90", "age91_120", "over120")

    for s in stores_data:
        loc = s["location"]
        ro_reviews = s.get("ro_reviews", {})
        adv_map = s.get("advisor_name_map", {})
        c_b = {b: 0 for b in buckets}
        r_b = {b: 0.0 for b in buckets}
        h_b = {b: 0.0 for b in buckets}
        cat_b = {b: {"c": 0.0, "w": 0.0, "i": 0.0} for b in buckets}
        ages = []

        for o in s["open_ros"]:
            ro_dt = o["ro_date_obj"] or ref_date
            age_days = max(0, (ref_date - ro_dt).days)
            ages.append(age_days)
            b_key, b_label = _age_bucket(age_days)

            m = ro_metrics[(s["store_code"], o["ro_no"])]
            rev = ro_reviews.get(o["ro_no"])
            if rev:
                gp_sum = rev.get("gpSummary", {})
                tot_sales = parse_float(gp_sum.get("totals", {}).get("sales"))
                c_cost = parse_float(gp_sum.get("customer", {}).get("cost"))
                w_cost = parse_float(gp_sum.get("warranty", {}).get("cost"))
                i_cost = parse_float(gp_sum.get("internal", {}).get("cost"))
                ch = rev.get("charges", {})
                ch_keys = ("Labor", "Parts", "Sublet", "P.O.L", "Miscellaneous")
                ch_c = sum(parse_float(ch.get(k, {}).get("c")) for k in ch_keys)
                ch_w = sum(parse_float(ch.get(k, {}).get("w")) for k in ch_keys)
                ch_i = sum(parse_float(ch.get(k, {}).get("i")) for k in ch_keys)
                ch_tot = ch_c + ch_w + ch_i
                tot_cost_rev = c_cost + w_cost + i_cost
                if tot_cost_rev == 0 and ch_tot > 0:
                    c_cost, w_cost, i_cost = ch_c, ch_w, ch_i
                    tot_cost_rev = ch_tot
                tot_hrs_rev = parse_float(rev.get("totalLaborHrs"))
                if tot_hrs_rev > 0 and tot_cost_rev > 0:
                    c_hrs = tot_hrs_rev * (c_cost / tot_cost_rev)
                    w_hrs = tot_hrs_rev * (w_cost / tot_cost_rev)
                    i_hrs = tot_hrs_rev * (i_cost / tot_cost_rev)
                elif tot_hrs_rev > 0 and ch_tot > 0:
                    c_hrs = tot_hrs_rev * (ch_c / ch_tot)
                    w_hrs = tot_hrs_rev * (ch_w / ch_tot)
                    i_hrs = tot_hrs_rev * (ch_i / ch_tot)
                elif tot_hrs_rev > 0:
                    c_hrs, w_hrs, i_hrs = (tot_hrs_rev, 0.0, 0.0) if m["w_hrs"] == 0 else (0.0, tot_hrs_rev, 0.0)
                else:
                    c_hrs, w_hrs, i_hrs = m["c_hrs"], m["w_hrs"], m["i_hrs"]
                tot_hrs = c_hrs + w_hrs + i_hrs
                tot_rev_amt = tot_sales if tot_sales > 0 else (ch_tot if ch_tot > 0 else tot_cost_rev)
                adv_display = (rev.get("advName") or "").strip() or adv_map.get(o["advisor_no"], o["advisor_no"])
                last_clk = (rev.get("lastClockDate") or "").strip() or (m["last_clock"].strftime("%d/%m/%y") if m["last_clock"] else "")
                is_wty = (
                    w_cost > 0
                    or ch_w > 0
                    or parse_float(gp_sum.get("warranty", {}).get("sales")) > 0
                    or any(j.get("saleType") == "W" for j in rev.get("jobs", []))
                    or m["w_hrs"] > 0
                )
            else:
                c_cost, w_cost, i_cost = m["c_cost"], m["w_cost"], m["i_cost"]
                c_hrs, w_hrs, i_hrs = m["c_hrs"], m["w_hrs"], m["i_hrs"]
                tot_rev_amt = c_cost + w_cost + i_cost
                tot_hrs = c_hrs + w_hrs + i_hrs
                adv_display = adv_map.get(o["advisor_no"], o["advisor_no"])
                last_clk = m["last_clock"].strftime("%d/%m/%y") if m["last_clock"] else ""
                is_wty = m["w_hrs"] > 0

            c_b[b_key] += 1
            r_b[b_key] += tot_rev_amt
            h_b[b_key] += tot_hrs
            cat_b[b_key]["c"] += c_cost
            cat_b[b_key]["w"] += w_cost
            cat_b[b_key]["i"] += i_cost

            data_table.append({
                "dealer": loc,
                "dealer_id": s["dealer_id"],
                "ro_no": o["ro_no"],
                "department": o["department"],
                "category": "Warranty" if is_wty else ("Internal" if o["dept_code"] in ("D", "R") else "In Progress"),
                "age": age_days,
                "age_cat": b_label,
                "advisor": adv_display,
                "open_ro_amt": f"$ {tot_rev_amt:,.2f}" if tot_rev_amt > 0 else "",
                "open_ro_amt_num": round(tot_rev_amt, 2),
                "ro_date": o["ro_date"],
                "promised_date": o["promised_date"],
                "last_clock_date": last_clk,
                "co_date": "",
                "delivery_date": "",
                "part_bo": "NO",
                "last_update": last_clk or o["ro_date"],
                "expected_close_date": o["promised_date"],
                "c_inv_status": "IN PROGRESS" if c_hrs > 0 or not is_wty else "N/A",
                "i_inv_status": "IN PROGRESS" if i_hrs > 0 else "N/A",
                "w_inv_status": "IN PROGRESS" if is_wty else "N/A",
                "wty_dept": "YES" if ("WTY" in (o["department"] or "").upper() or "WARRANTY" in (o["department"] or "").upper() or o["dept_code"] == "W") else "NO",
                "customer_name": o["customer_name"],
                "make": o["make"],
                "carline": o["carline"],
                "rego": o["rego"],
                "stock_no": o["tag"],
                "open_c_cost": f"{c_cost:.2f}",
                "open_w_cost": f"{w_cost:.2f}",
                "open_i_cost": f"{i_cost:.2f}",
                "open_c_hrs": f"{c_hrs:.2f}",
                "open_w_hrs": f"{w_hrs:.2f}",
                "open_i_hrs": f"{i_hrs:.2f}",
                "advisor_notes": "",
            })

        tp_days = round(sum(ages) / len(ages), 1) if ages else 0.0
        cnt_rows.append({"location": loc, "throughputDays": tp_days, **c_b, "total": sum(c_b.values())})
        rev_rows.append({"location": loc, **{k: round(v, 2) for k, v in r_b.items()}, "total": round(sum(r_b.values()), 2)})
        hrs_rows.append({"location": loc, **{k: round(v, 2) for k, v in h_b.items()}, "total": round(sum(h_b.values()), 2)})
        cost_rows.append({
            "location": loc,
            **{b: {k: round(val, 2) for k, val in cat_b[b].items()} for b in buckets},
            "total": {
                "c": round(sum(cat_b[b]["c"] for b in buckets), 2),
                "w": round(sum(cat_b[b]["w"] for b in buckets), 2),
                "i": round(sum(cat_b[b]["i"] for b in buckets), 2),
                "total": round(sum(cat_b[b]["c"] + cat_b[b]["w"] + cat_b[b]["i"] for b in buckets), 2),
            },
        })

    cnt_tot = {"location": "Total", **{b: sum(r[b] for r in cnt_rows) for b in buckets}, "total": sum(r["total"] for r in cnt_rows)}
    gt = max(1, cnt_tot["total"])
    cnt_pct = {**{b: f"{cnt_tot[b]/gt*100:.1f}%" for b in buckets}, "total": "100.0%"}

    rev_tot = {"location": "Total", **{b: round(sum(r[b] for r in rev_rows), 2) for b in buckets}, "total": round(sum(r["total"] for r in rev_rows), 2)}
    hrs_tot = {"location": "Total", **{b: round(sum(r[b] for r in hrs_rows), 2) for b in buckets}, "total": round(sum(r["total"] for r in hrs_rows), 2)}

    cost_tot = {
        b: {k: round(sum(r[b][k] for r in cost_rows), 2) for k in ("c", "w", "i")}
        for b in buckets
    }
    cost_grand = {
        "c": round(sum(r["total"]["c"] for r in cost_rows), 2),
        "w": round(sum(r["total"]["w"] for r in cost_rows), 2),
        "i": round(sum(r["total"]["i"] for r in cost_rows), 2),
        "total": round(sum(r["total"]["total"] for r in cost_rows), 2),
    }

    return {
        "report": "Open RO Report",
        "period": period_label,
        "throughputDays": round(sum(r["throughputDays"] for r in cnt_rows) / max(1, len(cnt_rows)), 1),
        "roCountByAge": {"rows": cnt_rows, "totals": cnt_tot, "percentages": cnt_pct},
        "roRevenueByAge": {"rows": rev_rows, "totals": rev_tot},
        "roWipHoursByAge": {"rows": hrs_rows, "totals": hrs_tot},
        "roCostsByAgeAndSalesCategory": {"rows": cost_rows, "totals": cost_tot, "grandTotals": cost_grand},
        "dataTable": data_table,
        "totalEntriesCount": len(data_table),
    }


def build_open_wty(stores_data, open_ro_payload, period_label, ref_date: date = None):
    dealership = stores_data[0]["location"] if len(stores_data) == 1 else GROUP_DEALER_NAME
    ref_dt = ref_date or date.today()
    buckets = ("current", "age31_60", "age61_90", "age91_120", "over120")
    statuses = [
        ("Sub Time Expired", "#3366cc"),
        ("No Tech Clocking", "#dc3912"),
        ("Sub Due NOW", "#ff9900"),
        ("In Progress", "#109618"),
    ]
    cnt_map = {st: {b: 0 for b in buckets} for st, _ in statuses}
    amt_map = {st: {b: 0.0 for b in buckets} for st, _ in statuses}
    wty_dept_map = {st: {"yes": 0, "no": 0} for st, _ in statuses}
    detail_rows = []

    for row in open_ro_payload["dataTable"]:
        w_cost = parse_float(row.get("open_w_cost"))
        w_hrs = parse_float(row.get("open_w_hrs"))
        is_wty = (
            row.get("category") == "Warranty"
            or row.get("wty_dept") == "YES"
            or w_cost > 0
            or w_hrs > 0
            or row.get("w_inv_status") == "IN PROGRESS"
        )
        if not is_wty:
            continue
        age = int(row.get("age", 0) or 0)
        b_key, _ = _age_bucket(age)
        last_clk_dt = parse_era_date(row.get("last_clock_date"))
        if not last_clk_dt:
            st = "No Tech Clocking"
            due_days = 14
        else:
            due_days = 14 - (ref_dt - last_clk_dt).days
            if due_days < 0:
                st = "Sub Time Expired"
            elif due_days <= 3:
                st = "Sub Due NOW"
            else:
                st = "In Progress"

        cnt_map[st][b_key] += 1
        amt_map[st][b_key] += w_cost
        flag_key = "yes" if row.get("wty_dept") == "YES" else "no"
        wty_dept_map[st][flag_key] += 1

        detail_rows.append({
            "location": row.get("dealer", ""),
            "dealer_id": row.get("dealer_id"),
            "wty_claim_status": st,
            "claim_sub_due_days": due_days,
            "ro_no": row.get("ro_no", ""),
            "department": row.get("department", ""),
            "category": row.get("category", ""),
            "age": age,
            "age_cat": row.get("age_cat", "CURRENT"),
            "last_update": row.get("last_update", ""),
            "expected_close_date": row.get("expected_close_date", ""),
            "c_inv_status": row.get("c_inv_status", ""),
            "i_inv_status": row.get("i_inv_status", ""),
            "w_inv_status": row.get("w_inv_status", ""),
            "wty_dept": row.get("wty_dept", "NO"),
            "advisor": row.get("advisor", ""),
            "part_bo": row.get("part_bo", "NO"),
            "ro_date": row.get("ro_date", ""),
            "promised_date": row.get("promised_date", ""),
            "last_clock_date": row.get("last_clock_date", ""),
            "customer_name": row.get("customer_name", ""),
            "make": row.get("make", ""),
            "carline": row.get("carline", ""),
            "rego": row.get("rego", ""),
            "stock_no": row.get("stock_no", ""),
            "open_c_cost": row.get("open_c_cost", "0.00"),
            "open_w_cost": row.get("open_w_cost", "0.00"),
            "open_i_cost": row.get("open_i_cost", "0.00"),
            "open_ro_amt_num": row.get("open_ro_amt_num", 0.0),
        })

    ro_rows = []
    cost_rows = []
    ro_pie = []
    cost_pie = []
    dept_rows = []

    tot_cnt = sum(sum(cnt_map[st].values()) for st, _ in statuses)
    tot_amt = sum(sum(amt_map[st].values()) for st, _ in statuses)

    for st, color in statuses:
        c_row = {"status": st, **cnt_map[st], "total": sum(cnt_map[st].values())}
        a_row = {"status": st, **{b: round(amt_map[st][b], 2) for b in buckets}, "total": round(sum(amt_map[st].values()), 2)}
        d_yes = wty_dept_map[st]["yes"]
        d_no = wty_dept_map[st]["no"]
        dept_rows.append({"status": st, "yes": d_yes, "no": d_no, "total": d_yes + d_no})
        ro_rows.append(c_row)
        cost_rows.append(a_row)
        ro_pie.append({"name": st, "pct": round(c_row["total"] / max(1, tot_cnt) * 100, 1), "count": c_row["total"], "color": color})
        cost_pie.append({"name": st, "pct": round(a_row["total"] / max(0.01, tot_amt) * 100, 1), "amount": a_row["total"], "color": color})

    ro_gt = {"status": "Grand Total", **{b: sum(r[b] for r in ro_rows) for b in buckets}, "total": tot_cnt}
    ro_pct = {**{b: f"{ro_gt[b]/max(1, tot_cnt)*100:.1f}%" for b in buckets}, "total": "100.0%"}
    cost_gt = {"status": "Grand Total", **{b: round(sum(r[b] for r in cost_rows), 2) for b in buckets}, "total": round(tot_amt, 2)}
    dept_gt = {
        "status": "Grand Total",
        "yes": sum(r["yes"] for r in dept_rows),
        "no": sum(r["no"] for r in dept_rows),
        "total": sum(r["total"] for r in dept_rows),
    }

    return {
        "report": "Open Warranty Analysis",
        "period": period_label,
        "dealership": dealership,
        "roTotalsByClaimStatus": {"rows": ro_rows, "grandTotal": ro_gt, "percentages": ro_pct, "pieChart": ro_pie},
        "wtyCostByClaimStatus": {"rows": cost_rows, "grandTotal": cost_gt, "pieChart": cost_pie},
        "roTotalsByWtyDeptFlag": {"rows": dept_rows, "grandTotal": dept_gt},
        "dataTable": detail_rows,
    }


def build_advisor_reports(stores_data, activity_map, start_dt: date, end_dt: date, period_label: str):
    days_traded = max(1, len({rt["date_obj"] for s in stores_data for rt in s["ro_time"] if rt["date_obj"] and rt["date_obj"].weekday() < 5}))
    tot_work_days = month_workdays(end_dt)

    # Aggregate financial totals from Advisor Performance (ALL) + Activity Analysis
    total_lab_sale = sum(a["labour_sale"] for s in stores_data for a in s["adv_perf"]["ALL"])
    total_lab_gp = sum(a["labour_gp"] for s in stores_data for a in s["adv_perf"]["ALL"])
    total_part_sale = sum(a["part_sale"] for s in stores_data for a in s["adv_perf"]["ALL"])
    total_part_gp = sum(a["part_gp"] for s in stores_data for a in s["adv_perf"]["ALL"])
    total_sublet = sum(a["sublet"] for s in stores_data for a in s["adv_perf"]["ALL"])
    total_supplies = sum(a["supplies"] for s in stores_data for a in s["adv_perf"]["ALL"])

    aa_gross = sum(activity_map.get(s["store_code"], {}).get("total_gross", 0.0) for s in stores_data)
    mtd_gp = round(aa_gross if aa_gross > 0 else (total_lab_gp + total_part_gp), 2)
    mtd_lab_gp = round(total_lab_gp, 2)

    # Daily tracker: prefer exact Activity Analysis RO-Detail daily gross; fall back to RO Time sold-hours weighting
    aa_daily_gross = defaultdict(float)
    for s in stores_data:
        for item in s.get("aa_ro_detail", []):
            if item["date_obj"]:
                aa_daily_gross[item["date_obj"]] += item["gross"]

    daily_sold = defaultdict(float)
    for s in stores_data:
        for rt in s["ro_time"]:
            if rt["date_obj"]:
                daily_sold[rt["date_obj"]] += rt["sold_hrs"]
    tot_sold_hrs = sum(daily_sold.values()) or 1.0

    all_daily_dates = sorted(set(daily_sold.keys()) | set(aa_daily_gross.keys()))
    use_exact_aa_daily = bool(aa_daily_gross)

    daily_records = []
    daily_lab_records = []
    gp_graph_rows = []
    lab_graph_rows = []
    cum_gp = 0.0
    cum_lab = 0.0

    for d_obj in all_daily_dates:
        w = daily_sold.get(d_obj, 0.0) / tot_sold_hrs
        d_gp = round(aa_daily_gross[d_obj], 2) if use_exact_aa_daily else round(mtd_gp * w, 2)
        d_lab = round(mtd_lab_gp * w, 2)
        cum_gp = round(cum_gp + d_gp, 2)
        cum_lab = round(cum_lab + d_lab, 2)
        label = d_obj.strftime("%A %d").replace(" 0", " ")
        daily_records.append({
            "date": label,
            "isoDate": d_obj.isoformat(),
            "dailyActual": f"{d_gp:,.2f}",
            "actVsDailyTarget": f"{d_gp:,.2f}",
            "mtdTarget": "0.00",
            "mtdActual": f"{cum_gp:,.2f}",
            "actVsMthTarget": f"{cum_gp:,.2f}",
            "isHoliday": False,
        })
        daily_lab_records.append({
            "date": label,
            "isoDate": d_obj.isoformat(),
            "dailyActual": d_lab,
            "actVsDailyTarget": d_lab,
            "mtdTarget": 0,
            "mtdActual": cum_lab,
            "actVsMthTarget": cum_lab,
        })
        gp_graph_rows.append({"isoDate": d_obj.isoformat(), "c": [{"v": d_obj.strftime("%d %b")}, {"v": 0}, {"v": cum_gp}]})
        lab_graph_rows.append({"isoDate": d_obj.isoformat(), "c": [{"v": d_obj.strftime("%d %b")}, {"v": 0}, {"v": cum_lab}]})

    # Dept Sales Perf by Category (C, I, W)
    dept_cat_cols = [
        {"label": "Sale Cat", "type": "string", "id": "sale_cat"},
        {"label": "Invs", "type": "number", "id": "invs"},
        {"label": "Sales<br>Mix", "type": "number", "id": "sales_mix"},
        {"label": "RO<br>Sales", "type": "number", "id": "ro_sales"},
        {"label": "RO<br>GP", "type": "number", "id": "ro_gp"},
        {"label": "RO<br>GP%", "type": "number", "id": "ro_gp_pct"},
        {"label": "Svc<br>Sales", "type": "number", "id": "svc_sales"},
        {"label": "Svc<br>GP", "type": "number", "id": "svc_gp"},
        {"label": "Svc<br>GP%", "type": "number", "id": "svc_gp_pct"},
        {"label": "Svc<br>Sls/Inv", "type": "number", "id": "svc_sls_inv"},
        {"label": "Svc<br>GP/Inv", "type": "number", "id": "svc_gp_inv"},
        {"label": "Lab<br>Sale", "type": "number", "id": "lab_sale"},
        {"label": "Lab<br>GP", "type": "number", "id": "lab_gp"},
        {"label": "Lab<br>GP%", "type": "number", "id": "lab_gp_pct"},
        {"label": "Lab<br>Sale/Inv", "type": "number", "id": "lab_sale_inv"},
        {"label": "Effect<br>Lab Rate", "type": "number", "id": "eff_lab_rate"},
        {"label": "Part<br>Sale", "type": "number", "id": "part_sale"},
        {"label": "Part<br>GP", "type": "number", "id": "part_gp"},
        {"label": "Part<br>GP%", "type": "number", "id": "part_gp_pct"},
        {"label": "Part<br>Sale/Inv", "type": "number", "id": "part_sale_inv"},
        {"label": "Part $<br>/Lab $", "type": "number", "id": "part_lab_ratio"},
    ]
    c_all_same = all(
        s["adv_perf"]["C"] == s["adv_perf"]["ALL"] and s["adv_perf"]["W"] == s["adv_perf"]["ALL"]
        for s in stores_data if s["adv_perf"]["ALL"]
    )
    tot_sold_cwi = sum(rt["sold_hrs"] for s in stores_data for rt in s["ro_time"] if rt["cwi"] in ("C", "I", "W")) or 1.0
    if c_all_same:
        cat_tot_invs = max(1, sum(len({rt["ro"] for s in stores_data for rt in s["ro_time"] if rt["cwi"] == c}) for c in ("C", "I", "W")))
    else:
        cat_tot_invs = max(1, sum(a["count"] for c in ("C", "I", "W") for s in stores_data for a in s["adv_perf"][c]))
    dept_cat_rows = []
    for code, name in (("C", "Customer"), ("I", "Internal"), ("W", "Warranty")):
        sold_h = sum(rt["sold_hrs"] for s in stores_data for rt in s["ro_time"] if rt["cwi"] == code)
        if c_all_same:
            share = sold_h / tot_sold_cwi
            invs = len({rt["ro"] for s in stores_data for rt in s["ro_time"] if rt["cwi"] == code})
            ls = total_lab_sale * share
            lgp = total_lab_gp * share
            ps = total_part_sale * share
            pgp = total_part_gp * share
            sub = total_sublet * share
            sup = total_supplies * share
        else:
            items = [a for s in stores_data for a in s["adv_perf"][code]]
            invs = sum(a["count"] for a in items)
            ls = sum(a["labour_sale"] for a in items)
            lgp = sum(a["labour_gp"] for a in items)
            ps = sum(a["part_sale"] for a in items)
            pgp = sum(a["part_gp"] for a in items)
            sub = sum(a["sublet"] for a in items)
            sup = sum(a["supplies"] for a in items)
        ro_s = ls + ps + sub + sup
        ro_gp = lgp + pgp
        svc_s = ls + sub + sup
        svc_gp = lgp
        eff_r = (ls / sold_h) if sold_h > 0 else 0.0
        mix = invs / cat_tot_invs
        dept_cat_rows.append({
            "c": [
                {"v": name},
                {"v": invs},
                {"v": round(mix, 4), "f": f"{mix*100:.1f}%"},
                {"v": round(ro_s, 2), "f": f"$ {ro_s:,.0f}"},
                {"v": round(ro_gp, 2), "f": f"$ {ro_gp:,.0f}"},
                {"v": round(ro_gp / max(1, ro_s), 4), "f": f"{ro_gp/max(1, ro_s)*100:.1f}%"},
                {"v": round(svc_s, 2), "f": f"$ {svc_s:,.0f}"},
                {"v": round(svc_gp, 2), "f": f"$ {svc_gp:,.0f}"},
                {"v": round(svc_gp / max(1, svc_s), 4), "f": f"{svc_gp/max(1, svc_s)*100:.1f}%"},
                {"v": round(svc_s / max(1, invs), 2), "f": f"$ {svc_s/max(1, invs):,.2f}"},
                {"v": round(svc_gp / max(1, invs), 2), "f": f"$ {svc_gp/max(1, invs):,.2f}"},
                {"v": round(ls, 2), "f": f"$ {ls:,.0f}"},
                {"v": round(lgp, 2), "f": f"$ {lgp:,.0f}"},
                {"v": round(lgp / max(1, ls), 4), "f": f"{lgp/max(1, ls)*100:.1f}%"},
                {"v": round(ls / max(1, invs), 2), "f": f"$ {ls/max(1, invs):,.2f}"},
                {"v": round(eff_r, 2), "f": f"$ {eff_r:,.2f}"},
                {"v": round(ps, 2), "f": f"$ {ps:,.0f}"},
                {"v": round(pgp, 2), "f": f"$ {pgp:,.0f}"},
                {"v": round(pgp / max(1, ps), 4), "f": f"{pgp/max(1, ps)*100:.1f}%"},
                {"v": round(ps / max(1, invs), 2), "f": f"$ {ps/max(1, invs):,.2f}"},
                {"v": round(ps / max(1, ls), 2), "f": f"$ {ps/max(1, ls):,.2f}"},
            ]
        })

    # Store-level and C/I/W category-level labour metrics for Adv Perf 2 hours & efficiency
    store_metrics = {}
    for s in stores_data:
        loc = s["location"]
        open_set = {o["ro_no"] for o in s["open_ros"]}
        inv_rts = [rt for rt in s["ro_time"] if not (rt["ro"] in open_set and rt["sold_hrs"] == 0)]
        st_sold = sum(rt["sold_hrs"] for rt in inv_rts)
        st_clock = sum(rt["clock_hrs"] for rt in inv_rts)
        st_ls = sum(a["labour_sale"] for a in s["adv_perf"]["ALL"])
        st_eff_rate = (st_ls / st_sold) if st_sold > 0 else 155.0
        st_eff_ratio = (st_sold / st_clock) if st_clock > 0 else 1.0
        c_distinct = (
            s["adv_perf"]["C"] != s["adv_perf"]["ALL"]
            or s["adv_perf"]["W"] != s["adv_perf"]["ALL"]
        )
        cat_eff_rate = {}
        cat_eff_ratio = {}
        for c_code in ("C", "I", "W"):
            c_sold = sum(rt["sold_hrs"] for rt in inv_rts if rt["cwi"] == c_code)
            c_clock = sum(rt["clock_hrs"] for rt in inv_rts if rt["cwi"] == c_code)
            c_ls = sum(a["labour_sale"] for a in s["adv_perf"][c_code])
            cat_eff_rate[c_code] = (c_ls / c_sold) if (c_distinct and c_sold > 0 and c_ls > 0) else st_eff_rate
            cat_eff_ratio[c_code] = (c_sold / c_clock) if (c_sold > 0 and c_clock > 0) else st_eff_ratio
        aa_cat = s.get("aa_category", {})
        pol_cat = aa_cat.get("P.O.L.", {})
        sub_cat = aa_cat.get("Sublet", {})
        st_ro_tot = sum(
            a["labour_sale"] + a["part_sale"] + a["sublet"] + a["supplies"]
            for a in s["adv_perf"]["ALL"]
        )
        store_metrics[loc] = {
            "eff_rate": st_eff_rate,
            "eff_ratio": st_eff_ratio,
            "c_distinct": c_distinct,
            "cat_eff_rate": cat_eff_rate,
            "cat_eff_ratio": cat_eff_ratio,
            "pol_sale": pol_cat.get("sale", 0.0),
            "pol_gp": pol_cat.get("gp", 0.0),
            "sub_gp_ratio": (sub_cat.get("gp", 0.0) / sub_cat["sale"]) if sub_cat.get("sale", 0.0) > 0 else 0.0,
            "st_ro_tot": st_ro_tot,
        }

    # Advisor Sales Perf tables (1, 2, 3, 4) aggregated by (advisor, location)
    adv_agg = defaultdict(lambda: {
        "invs": 0, "ls": 0.0, "lgp": 0.0, "ps": 0.0, "pgp": 0.0, "sub": 0.0, "sup": 0.0,
        "ls_by_cat": {"C": 0.0, "I": 0.0, "W": 0.0},
    })
    for s in stores_data:
        for a in s["adv_perf"]["ALL"]:
            k = (a["advisor"], s["location"])
            adv_agg[k]["invs"] += a["count"]
            adv_agg[k]["ls"] += a["labour_sale"]
            adv_agg[k]["lgp"] += a["labour_gp"]
            adv_agg[k]["ps"] += a["part_sale"]
            adv_agg[k]["pgp"] += a["part_gp"]
            adv_agg[k]["sub"] += a["sublet"]
            adv_agg[k]["sup"] += a["supplies"]
        if store_metrics[s["location"]]["c_distinct"]:
            for c_code in ("C", "I", "W"):
                for a in s["adv_perf"][c_code]:
                    k = (a["advisor"], s["location"])
                    if k in adv_agg:
                        adv_agg[k]["ls_by_cat"][c_code] += a["labour_sale"]

    adv1_rows, adv2_rows, adv3_rows, adv4_rows, ontime_rows = [], [], [], [], []
    for (adv, loc), v in sorted(adv_agg.items(), key=lambda x: (-x[1]["ls"], x[0][0])):
        invs = max(1, v["invs"])
        ro_s = v["ls"] + v["ps"] + v["sub"] + v["sup"]
        ro_gp = v["lgp"] + v["pgp"]
        svc_s = v["ls"] + v["sub"] + v["sup"]
        svc_gp = v["lgp"]
        adv1_rows.append({
            "c": [
                {"v": adv}, {"v": loc}, {"v": v["invs"]},
                {"v": round(ro_s, 2), "f": f"$ {ro_s:,.2f}"},
                {"v": round(ro_gp, 2), "f": f"$ {ro_gp:,.2f}"},
                {"v": round(ro_gp / max(1, ro_s), 4), "f": f"{ro_gp/max(1, ro_s)*100:.1f} %"},
                {"v": round(ro_s / invs, 2), "f": f"$ {ro_s/invs:,.2f}"},
                {"v": round(ro_gp / invs, 2), "f": f"$ {ro_gp/invs:,.2f}"},
                {"v": round(svc_s, 2), "f": f"$ {svc_s:,.2f}"},
                {"v": round(svc_gp, 2), "f": f"$ {svc_gp:,.2f}"},
                {"v": round(svc_gp / max(1, svc_s), 4), "f": f"{svc_gp/max(1, svc_s)*100:.1f} %"},
                {"v": round(svc_s / invs, 2), "f": f"$ {svc_s/invs:,.2f}"},
                {"v": round(svc_gp / invs, 2), "f": f"$ {svc_gp/invs:,.2f}"},
                {"v": 0, "f": "-"}, {"v": 0, "f": "-"},
            ]
        })

        sm = store_metrics[loc]
        st_rate = sm["eff_rate"]
        st_ratio = sm["eff_ratio"]
        cat_ls_sum = sum(v["ls_by_cat"].values())
        if sm["c_distinct"] and cat_ls_sum > 0:
            tot_hrs_sold = sum(
                v["ls_by_cat"][c] / sm["cat_eff_rate"][c]
                for c in ("C", "I", "W")
                if sm["cat_eff_rate"][c] > 0
            )
            tot_hrs_clocked = sum(
                (v["ls_by_cat"][c] / sm["cat_eff_rate"][c]) / sm["cat_eff_ratio"][c]
                for c in ("C", "I", "W")
                if sm["cat_eff_rate"][c] > 0 and sm["cat_eff_ratio"][c] > 0
            )
            rem_ls = v["ls"] - cat_ls_sum
            if rem_ls > 0.01 and st_rate > 0:
                rem_sold = rem_ls / st_rate
                tot_hrs_sold += rem_sold
                tot_hrs_clocked += (rem_sold / st_ratio) if st_ratio > 0 else 0.0
        else:
            tot_hrs_sold = (v["ls"] / st_rate) if st_rate > 0 else 0.0
            tot_hrs_clocked = (tot_hrs_sold / st_ratio) if st_ratio > 0 else 0.0

        hrs_sold_inv = tot_hrs_sold / invs
        hrs_clk_inv = tot_hrs_clocked / invs
        eff_lab_rate = (v["ls"] / tot_hrs_sold) if tot_hrs_sold > 0 else 0.0
        lab_rcvy_rate = (v["ls"] / tot_hrs_clocked) if tot_hrs_clocked > 0 else 0.0
        efficiency = (tot_hrs_sold / tot_hrs_clocked) if tot_hrs_clocked > 0 else 0.0

        adv2_rows.append({
            "c": [
                {"v": adv}, {"v": loc},
                {"v": round(v["ls"], 2), "f": f"$ {v['ls']:,.2f}"},
                {"v": round(v["lgp"], 2), "f": f"$ {v['lgp']:,.2f}"},
                {"v": round(v["lgp"] / max(1, v["ls"]), 4), "f": f"{v['lgp']/max(1, v['ls'])*100:.2f} %"},
                {"v": round(v["ls"] / invs, 2), "f": f"$ {v['ls']/invs:,.2f}"},
                {"v": round(v["lgp"] / invs, 2), "f": f"$ {v['lgp']/invs:,.2f}"},
                {"v": round(tot_hrs_sold, 2), "f": f"{tot_hrs_sold:,.2f}"},
                {"v": round(tot_hrs_clocked, 2), "f": f"{tot_hrs_clocked:,.2f}"},
                {"v": round(hrs_sold_inv, 2), "f": f"{hrs_sold_inv:.2f}"},
                {"v": round(hrs_clk_inv, 2), "f": f"{hrs_clk_inv:.2f}"},
                {"v": round(eff_lab_rate, 2), "f": f"$ {eff_lab_rate:,.2f}"},
                {"v": round(lab_rcvy_rate, 2), "f": f"$ {lab_rcvy_rate:,.2f}"},
                {"v": round(efficiency, 4), "f": f"{efficiency*100:.2f} %"},
            ]
        })
        pol_share = (ro_s / sm["st_ro_tot"]) if sm["st_ro_tot"] > 0 else 0.0
        pol_sale = round(sm["pol_sale"] * pol_share, 2)
        pol_gp = round(sm["pol_gp"] * pol_share, 2)
        pol_gp_pct = (pol_gp / pol_sale) if pol_sale > 0 else 0.0
        sub_gp = round(v["sub"] * sm["sub_gp_ratio"], 2)
        sub_gp_pct = (sub_gp / v["sub"]) if v["sub"] > 0 else 0.0
        adv3_rows.append({
            "c": [
                {"v": adv}, {"v": loc},
                {"v": round(v["ps"], 2), "f": f"$ {v['ps']:,.2f}"},
                {"v": round(v["pgp"], 2), "f": f"$ {v['pgp']:,.2f}"},
                {"v": round(v["pgp"] / max(1, v["ps"]), 4), "f": f"{v['pgp']/max(1, v['ps'])*100:.2f} %"},
                {"v": round(v["ps"] / invs, 2), "f": f"$ {v['ps']/invs:,.2f}"},
                {"v": round(v["pgp"] / invs, 2), "f": f"$ {v['pgp']/invs:,.2f}"},
                {"v": pol_sale, "f": f"$ {pol_sale:,.2f}"},
                {"v": pol_gp, "f": f"$ {pol_gp:,.2f}"},
                {"v": round(pol_gp_pct, 4), "f": f"{pol_gp_pct*100:.2f} %"},
                {"v": round(pol_sale / invs, 2), "f": f"$ {pol_sale/invs:,.2f}"},
                {"v": round(pol_gp / invs, 2), "f": f"$ {pol_gp/invs:,.2f}"},
                {"v": round(v["sub"], 2), "f": f"$ {v['sub']:,.2f}"},
                {"v": sub_gp, "f": f"$ {sub_gp:,.2f}"},
                {"v": round(sub_gp_pct, 4), "f": f"{sub_gp_pct*100:.2f} %"},
                {"v": round(v["sub"] / invs, 2), "f": f"$ {v['sub']/invs:,.2f}"},
                {"v": round(sub_gp / invs, 2), "f": f"$ {sub_gp/invs:,.2f}"},
                {"v": round(v["sup"], 2), "f": f"$ {v['sup']:,.2f}"},
                {"v": round(v["sup"] / invs, 2), "f": f"$ {v['sup']/invs:,.2f}"},
                {"v": 0, "f": "$ 0.00"},
            ]
        })
        adv4_rows.append({
            "c": [
                {"v": adv}, {"v": loc}, {"v": "-", "f": "-"}, {"v": "-", "f": "-"},
                {"v": v["invs"]}, {"v": round(v["invs"] / days_traded, 1)},
                {"v": v["invs"]}, {"v": round(v["invs"] / days_traded, 1)},
                {"v": v["invs"]}, {"v": 1.0, "f": "100.0 %"},
                {"v": 0}, {"v": 0, "f": "N/A"}, {"v": 0, "f": "N/A"},
            ]
        })

    # On-Time Performance from Open RO promised_date vs invoice_date (or end_dt if uninvoiced)
    ontime_agg = defaultdict(lambda: {"ros": set(), "on_time": 0, "late": 0})
    oro_lookup = {}
    rev_lookup = {}
    aa_ro_lookup = {}
    edit_lookup = {}

    for s in stores_data:
        loc = s["location"]
        adv_map = s.get("advisor_name_map", {})
        for ro_no, rev in s.get("ro_reviews", {}).items():
            rev_lookup[(loc, ro_no)] = rev
        for item in s.get("aa_ro_detail", []):
            aa_ro_lookup[(loc, item["ro_no"])] = item
        for ed in s.get("ro_edit_acct", []):
            edit_lookup[(loc, ed["ro_no"])] = ed
        for o in s["open_ros"]:
            ro_no = o["ro_no"]
            oro_lookup[(loc, ro_no)] = o
            adv_no = o["advisor_no"].strip()
            rev_o = s.get("ro_reviews", {}).get(ro_no, {})
            adv_name = (rev_o.get("advName") or "").strip() or adv_map.get(adv_no, "")
            adv_label = adv_name or (f"Advisor #{adv_no}" if adv_no else "Unassigned")
            k = (adv_label, loc)
            if ro_no in ontime_agg[k]["ros"]:
                continue
            ontime_agg[k]["ros"].add(ro_no)
            prom_dt = parse_era_date(o["promised_date"])
            inv_dt = parse_era_date(o["invoice_date"])
            if prom_dt:
                cmp_dt = inv_dt or end_dt
                if cmp_dt <= prom_dt:
                    ontime_agg[k]["on_time"] += 1
                else:
                    ontime_agg[k]["late"] += 1

    for (adv_label, loc), ot in sorted(ontime_agg.items(), key=lambda x: (-len(x[1]["ros"]), x[0][0])):
        u_cnt = len(ot["ros"])
        evaluated = ot["on_time"] + ot["late"]
        ot_pct = (ot["on_time"] / evaluated) if evaluated > 0 else 0.0
        late_pct = (ot["late"] / evaluated) if evaluated > 0 else 0.0
        ontime_rows.append({
            "c": [
                {"v": adv_label},
                {"v": loc},
                {"v": u_cnt},
                {"v": ot["on_time"]},
                {"v": ot["late"]},
                {"v": round(ot_pct, 4), "f": f"{ot_pct*100:.1f} %"},
                {"v": round(late_pct, 4), "f": f"{late_pct*100:.1f} %"},
            ]
        })

    # Misc Sales Analysis from Activity Analysis Misc. + Open RO Review Miscellaneous charges
    misc_acct_agg = defaultdict(lambda: {"desc": "", "method": "", "docs": 0, "total": 0.0})
    for s in stores_data:
        loc = s["location"]
        sc = s["store_code"]
        aa_misc = s.get("aa_category", {}).get("Misc.", {})
        if aa_misc.get("sale", 0.0) != 0.0:
            k = f"MISC-{sc}"
            misc_acct_agg[k]["desc"] = f"{loc} — Invoiced Misc / Supplies"
            misc_acct_agg[k]["method"] = "Service Invoiced"
            misc_acct_agg[k]["docs"] += 1
            misc_acct_agg[k]["total"] += aa_misc["sale"]
        for ro_no, rev in s.get("ro_reviews", {}).items():
            misc_ch = (rev.get("charges") or {}).get("Miscellaneous") or {}
            for cwi_key, label in (("c", "Customer"), ("w", "Warranty"), ("i", "Internal")):
                val = parse_float(misc_ch.get(cwi_key))
                if val != 0.0:
                    k = f"OPEN-{sc}-{cwi_key.upper()}"
                    misc_acct_agg[k]["desc"] = f"{loc} — Open RO Misc ({label})"
                    misc_acct_agg[k]["method"] = label
                    misc_acct_agg[k]["docs"] += 1
                    misc_acct_agg[k]["total"] += val

    misc_cols = [
        {"label": "Misc Acct", "type": "string"},
        {"label": "Acct Description", "type": "string"},
        {"label": "Payment Method", "type": "string"},
        {"label": "Docs", "type": "number"},
        {"label": "Total", "type": "number"},
    ]
    misc_rows = [
        {
            "c": [
                {"v": acct},
                {"v": m["desc"]},
                {"v": m["method"]},
                {"v": m["docs"]},
                {"v": round(m["total"], 2), "f": f"$ {m['total']:,.2f}"},
            ]
        }
        for acct, m in sorted(misc_acct_agg.items(), key=lambda x: -abs(x[1]["total"]))
    ]

    # Invoice/RO rows aggregated from RO Time + RO Edit Listing + AA RO-Detail + RO Review (capped at 2500 rows)
    ro_grp = defaultdict(lambda: {"loc": "", "date": "", "team": "", "cwi": "C", "sold": 0.0, "clock": 0.0, "cost": 0.0})
    for s in stores_data:
        for rt in s["ro_time"]:
            k = (s["location"], rt["ro"])
            ro_grp[k]["loc"] = s["location"]
            ro_grp[k]["date"] = rt["date"]
            ro_grp[k]["team"] = DEPT_CODE_MAP.get(rt["team"], rt["team"] or "SERVICE")
            ro_grp[k]["cwi"] = {"C": "Customer", "W": "Warranty", "I": "Internal"}.get(rt["cwi"], "Customer")
            ro_grp[k]["sold"] += rt["sold_hrs"]
            ro_grp[k]["clock"] += rt["clock_hrs"]
            ro_grp[k]["cost"] += rt["cost"]
        for ed in s.get("ro_edit_acct", []):
            k = (s["location"], ed["ro_no"])
            if k not in ro_grp:
                ro_grp[k]["loc"] = s["location"]
                ro_grp[k]["date"] = ed["invoice_date"]
                ro_grp[k]["team"] = "SERVICE"
                ro_grp[k]["cwi"] = "Customer"

    eff_rate = (total_lab_sale / tot_sold_hrs) if tot_sold_hrs > 0 else 155.0
    inv_rows = []
    for (loc, ro_no), v in list(ro_grp.items())[:2500]:
        lab_sale = round(v["sold"] * eff_rate, 2)
        lab_cost = round(v["cost"], 2)
        lab_gp = round(lab_sale - lab_cost, 2)
        eff_pct = round(v["sold"] / v["clock"] * 100, 1) if v["clock"] > 0 else 0.0
        gp_pct = round(lab_gp / lab_sale * 100, 1) if lab_sale > 0 else 0.0

        oro = oro_lookup.get((loc, ro_no))
        rev = rev_lookup.get((loc, ro_no))
        ed = edit_lookup.get((loc, ro_no))
        aa_ro = aa_ro_lookup.get((loc, ro_no))

        inv_no = ed["invoice_no"] if ed else ro_no
        trans_dt = (ed["invoice_date"] if ed else "") or (aa_ro["date"] if aa_ro else "") or v["date"]
        ro_open_date = (rev.get("roDateIn") if rev else "") or (oro["ro_date"] if oro else "") or trans_dt
        ro_close_date = (oro["invoice_date"] if oro else "") or trans_dt
        advisor_val = (rev.get("advName") if rev else "") or (f"Advisor #{oro['advisor_no']}" if oro and oro["advisor_no"] else "—")
        make_val = (oro["make_code"] if oro else "") or "ALL"
        ro_prom = (rev.get("promDate") if rev else "") or (oro["promised_date"] if oro else "") or ""
        cust_name = (rev.get("custName") if rev else "") or (oro["customer_name"] if oro else "") or (ed["customer"] if ed else "") or ""
        rego_val = (rev.get("rego") if rev else "") or (oro["rego"] if oro else "") or ""
        vin_val = (rev.get("vin") if rev else "") or ""

        part_sale, part_cost = 0.0, 0.0
        pol_sale_r, pol_cost_r = 0.0, 0.0
        sub_sale_r, sub_cost_r = 0.0, 0.0
        misc_sale_r = 0.0
        if rev:
            ch = rev.get("charges", {})
            sum_cwi = lambda key: sum(parse_float(ch.get(key, {}).get(c)) for c in ("c", "w", "i"))
            rev_lab = sum_cwi("Labor")
            part_sale = round(sum_cwi("Parts"), 2)
            pol_sale_r = round(sum_cwi("P.O.L"), 2)
            sub_sale_r = round(sum_cwi("Sublet"), 2)
            misc_sale_r = round(sum_cwi("Miscellaneous"), 2)
            if rev_lab > 0:
                lab_sale = round(rev_lab, 2)
            gp_tot = rev.get("gpSummary", {}).get("totals", {})
            if parse_float(gp_tot.get("sales")) > 0:
                inv_ex = round(parse_float(gp_tot.get("sales")), 2)
                ro_gp_val = round(parse_float(gp_tot.get("gp")), 2)
                ro_gp_pct_val = round(parse_float(gp_tot.get("gpPct")), 1)
            else:
                inv_ex = round(lab_sale + part_sale + pol_sale_r + sub_sale_r + misc_sale_r, 2)
                ro_gp_val = round(lab_gp, 2)
                ro_gp_pct_val = round(ro_gp_val / inv_ex * 100, 1) if inv_ex > 0 else 0.0
        elif aa_ro:
            inv_ex = round(aa_ro["sale"], 2)
            ro_gp_val = round(aa_ro["gross"], 2)
            ro_gp_pct_val = round(aa_ro["gross_pct"], 1)
        else:
            inv_ex = lab_sale
            ro_gp_val = lab_gp
            ro_gp_pct_val = gp_pct

        inv_inc = round(ed["total"], 2) if ed and ed["total"] != 0 else round(inv_ex * 1.1, 2)
        svc_sales_r = round(lab_sale + sub_sale_r + misc_sale_r, 2)
        misc_acct_val = ed["acct_no"] if ed and ed["acct_no"] else "(NA)"

        prom_dt = parse_era_date(ro_prom)
        inv_dt_cmp = parse_era_date(ro_close_date)
        if prom_dt:
            on_time_flag = "YES" if (inv_dt_cmp or end_dt) <= prom_dt else "NO"
        else:
            on_time_flag = "N/A"

        inv_rows.append([
            loc, inv_no, "YES", trans_dt, ro_open_date, ro_close_date, "0",
            advisor_val, make_val, v["cwi"], v["cwi"].upper(), v["team"], ro_no,
            f"{v['sold']:.2f}", f"{v['clock']:.2f}", f"{eff_pct:.1f}",
            f"{v['sold'] - v['clock']:.2f}", f"{inv_ex:.2f}", f"{inv_inc:.2f}",
            f"{ro_gp_val:.2f}", f"{ro_gp_pct_val:.1f}", f"{svc_sales_r:.2f}", f"{lab_gp:.2f}", f"{gp_pct:.1f}",
            f"{lab_sale:.2f}", f"{lab_cost:.2f}", f"{lab_gp:.2f}", f"{gp_pct:.1f}",
            f"{(lab_sale / v['sold']):.2f}" if v["sold"] > 0 else "0.00",
            f"{part_sale:.2f}", f"{part_cost:.2f}", f"{pol_sale_r:.2f}", f"{pol_cost_r:.2f}", f"{sub_sale_r:.2f}", f"{sub_cost_r:.2f}",
            ro_prom, "", "", cust_name, rego_val, "YES", "NO", "YES", on_time_flag, f"{misc_sale_r:.2f}", misc_acct_val, f"{misc_sale_r:.2f}", "0.00", trans_dt, vin_val,
        ])

    inv_columns = [
        {"title": "Location", "className": "searchable", "key": "location"},
        {"title": "RO/Ref#", "key": "invoice_no"},
        {"title": "Posted", "className": "searchable", "key": "posted"},
        {"title": "Trans Date", "key": "trans_date"},
        {"title": "RO Open Date", "key": "ro_open_date"},
        {"title": "RO Close Date", "key": "ro_close_date"},
        {"title": "Inv Days", "className": "numeric", "key": "inv_days"},
        {"title": "Advisor", "className": "searchable", "key": "advisor"},
        {"title": "Acctg Make", "className": "searchable", "key": "acctg_make"},
        {"title": "Sales Cat", "className": "searchable", "key": "sales_cat"},
        {"title": "Sale Type", "className": "searchable", "key": "sale_type"},
        {"title": "Dept", "className": "searchable", "key": "dept"},
        {"title": "RO", "key": "ro"},
        {"title": "Inv Bill Hrs", "className": "numeric", "key": "inv_bill_hrs"},
        {"title": "Inv Clk Hrs", "className": "numeric", "key": "inv_clk_hrs"},
        {"title": "Lab Eff%", "className": "numeric percent", "key": "lab_eff_pct"},
        {"title": "Hrs Var", "className": "numeric", "key": "hrs_var"},
        {"title": "Inv Amt Ex GST", "className": "numeric dollar", "key": "inv_amt_ex_gst"},
        {"title": "Inv Amt Inc GST", "className": "numeric dollar", "key": "inv_amt_inc_gst"},
        {"title": "Total RO GP", "className": "numeric dollar", "key": "total_ro_gp"},
        {"title": "Total RO GP%", "className": "numeric percent", "key": "total_ro_gp_pct"},
        {"title": "Total Svc Sales", "className": "numeric dollar", "key": "total_svc_sales"},
        {"title": "Total Svc GP", "className": "numeric dollar", "key": "total_svc_gp"},
        {"title": "Total Svc GP%", "className": "numeric percent", "key": "total_svc_gp_pct"},
        {"title": "Labour Sale", "className": "numeric dollar", "key": "labour_sale"},
        {"title": "Labour Cost", "className": "numeric dollar", "key": "labour_cost"},
        {"title": "Labour GP", "className": "numeric dollar", "key": "labour_gp"},
        {"title": "Labour GP%", "className": "numeric percent", "key": "labour_gp_pct"},
        {"title": "Eff Lab Rate", "className": "numeric dollar", "key": "eff_lab_rate"},
        {"title": "Part Sale", "className": "numeric dollar", "key": "part_sale"},
        {"title": "Part Cost", "className": "numeric dollar", "key": "part_cost"},
        {"title": "POL Sale", "className": "numeric dollar", "key": "pol_sale"},
        {"title": "POL Cost", "className": "numeric dollar", "key": "pol_cost"},
        {"title": "Sublet Sale", "className": "numeric dollar", "key": "sublet_sale"},
        {"title": "Sublet Cost", "className": "numeric dollar", "key": "sublet_cost"},
        {"title": "RO Prom", "key": "ro_prom"},
        {"title": "Cust Inv", "key": "cust_inv"},
        {"title": "RO Cust Collect", "key": "ro_cust_collect"},
        {"title": "Customer Name", "key": "customer_name"},
        {"title": "Rego", "key": "rego"},
        {"title": "Svc Visit Flag", "className": "searchable", "key": "svc_visit_flag"},
        {"title": "FSA Flag", "className": "searchable", "key": "fsa_flag"},
        {"title": "Inv Cnt Flag", "className": "searchable", "key": "inv_cnt_flag"},
        {"title": "On Time Flag", "className": "searchable", "key": "on_time_flag"},
        {"title": "Misc Sale", "className": "numeric dollar", "key": "misc_sale"},
        {"title": "Misc Sale Acct", "key": "misc_sale_acct"},
        {"title": "Total Svc Misc Sale", "className": "numeric dollar", "key": "total_svc_misc_sale"},
        {"title": "Total Non Svc Misc Sales", "className": "numeric dollar", "key": "total_non_svc_misc_sales"},
        {"title": "Last Processed", "key": "last_processed"},
        {"title": "VIN", "key": "vin"},
    ]

    proj_gp = round(mtd_gp / days_traded * tot_work_days, 2)
    proj_lab = round(mtd_lab_gp / days_traded * tot_work_days, 2)
    avg_gp = round(mtd_gp / days_traded, 2)
    avg_lab = round(mtd_lab_gp / days_traded, 2)

    return {
        "report": "Advisor Reports",
        "period": f"{start_dt.strftime('%b %d, %Y')} - {end_dt.strftime('%b %d, %Y')}",
        "summary": {
            "invoiceMtdGrossProfitTotal": mtd_gp,
            "totalAdjustments": 0.0,
            "mtdGrossProfitTotal": mtd_gp,
            "targetGrossProfitTotal": 0.0,
            "mtdPercentOfTarget": 0.0,
            "projectedEomGrossProfit": proj_gp,
            "mtdDailyAverageGp": avg_gp,
            "requiredDailyGpToTarget": 0.0,
            "unappliedTimeCharge": 0.0,
            "partsGrossTransfer": 0.0,
            "otherIncomeDeductions": 0.0,
            "daysTraded": days_traded,
            "totalWorkDays": tot_work_days,
            "daysTradedPercentOfTarget": round(days_traded / tot_work_days * 100, 1),
            "svcDailyGrossTarget": 0.0,
        },
        "dailyRecords": daily_records,
        "dailyGpTrackerGraphData": {"cols": [{"label": "Date", "type": "string"}, {"label": "Target GP", "type": "number"}, {"label": "Sales GP", "type": "number"}], "rows": gp_graph_rows},
        "dailyLabTrackerGraphData": {"cols": [{"label": "Date", "type": "string"}, {"label": "Target GP", "type": "number"}, {"label": "Sales GP", "type": "number"}], "rows": lab_graph_rows},
        "dailyLabourSummary": {
            "mtdLabourGpTotal": mtd_lab_gp,
            "targetLabourGpTotal": 0,
            "mtdPercentOfTarget": 0,
            "projectedEomLabourGp": proj_lab,
            "mtdDailyAverageLabourGp": avg_lab,
            "requiredDailyLabourGpToTarget": 0,
            "daysTraded": days_traded,
            "totalWorkDays": tot_work_days,
            "daysTradedPercentOfTarget": round(days_traded / tot_work_days * 100, 1),
            "labourDailyGrossTarget": 0,
        },
        "dailyLabourRecords": daily_lab_records,
        "deptSalesPerfCat": {"cols": dept_cat_cols, "rows": dept_cat_rows},
        "deptSalesPerfType": {"cols": dept_cat_cols, "rows": dept_cat_rows},
        "advSalesPerf1": {
            "cols": [
                {"label": "Advisor", "type": "string"}, {"label": "Location", "type": "string"}, {"label": "Invs", "type": "number"},
                {"label": "RO<br>Sales", "type": "number"}, {"label": "RO<br>GP", "type": "number"}, {"label": "RO<br>GP%", "type": "number"},
                {"label": "RO<br>Sls/Inv", "type": "number"}, {"label": "RO<br>GP/Inv", "type": "number"},
                {"label": "Svc<br>Sales", "type": "number"}, {"label": "Svc<br>GP", "type": "number"}, {"label": "Svc<br>GP%", "type": "number"},
                {"label": "Svc<br>Sls/Inv", "type": "number"}, {"label": "Svc<br>GP/Inv", "type": "number"},
                {"label": "Svc GP<br>Target", "type": "number"}, {"label": "Svc GP<br>Target%", "type": "number"},
            ],
            "rows": adv1_rows,
        },
        "advSalesPerf2": {
            "cols": [
                {"label": "Advisor", "type": "string"}, {"label": "Location", "type": "string"},
                {"label": "Lab<br>Sale", "type": "number"}, {"label": "Lab<br>GP", "type": "number"}, {"label": "Lab<br>GP%", "type": "number"},
                {"label": "Lab<br>Sale/Inv", "type": "number"}, {"label": "Lab<br>GP/Inv", "type": "number"},
                {"label": "Tot Hrs<br>Sold", "type": "number"}, {"label": "Tot Hrs<br>Clocked", "type": "number"},
                {"label": "Hrs Sold<br>/Inv", "type": "number"}, {"label": "Hrs Clock<br>/Inv", "type": "number"},
                {"label": "Eff Lab<br>Rate", "type": "number"}, {"label": "Lab Rcvy<br>Rate", "type": "number"}, {"label": "Efficiency %", "type": "number"},
            ],
            "rows": adv2_rows,
        },
        "advSalesPerf3": {
            "cols": [
                {"label": "Advisor", "type": "string"}, {"label": "Location", "type": "string"},
                {"label": "Part<br>Sale", "type": "number"}, {"label": "Part<br>GP", "type": "number"}, {"label": "Part<br>GP%", "type": "number"},
                {"label": "Part<br>Sale/Inv", "type": "number"}, {"label": "Part<br>GP/Inv", "type": "number"},
                {"label": "POL<br>Sale", "type": "number"}, {"label": "POL<br>GP", "type": "number"}, {"label": "POL<br>GP%", "type": "number"},
                {"label": "POL<br>Sale/Inv", "type": "number"}, {"label": "POL<br>GP/Inv", "type": "number"},
                {"label": "Sub<br>Sale", "type": "number"}, {"label": "Sub<br>GP", "type": "number"}, {"label": "Sub<br>GP%", "type": "number"},
                {"label": "Sub<br>Sale/Inv", "type": "number"}, {"label": "Sub<br>GP/Inv", "type": "number"},
                {"label": "Misc<br>Sale", "type": "number"}, {"label": "Misc<br>Sale/Inv", "type": "number"}, {"label": "Non Svc<br>Misc Sale", "type": "number"},
            ],
            "rows": adv3_rows,
        },
        "advSalesPerf4": {
            "cols": [
                {"label": "Advisor", "type": "string"}, {"label": "Location", "type": "string"},
                {"label": "CSI", "type": "number"}, {"label": "On Time<br>%", "type": "number"},
                {"label": "Unique<br>RO Count", "type": "number"}, {"label": "ROs/Day", "type": "number"},
                {"label": "Unique<br>Veh Cnt", "type": "number"}, {"label": "Vehs<br>/Day", "type": "number"},
                {"label": "Svc Visit<br>RO Cnt", "type": "number"}, {"label": "Svc Visit<br>/RO %", "type": "number"},
                {"label": "FSA<br>Count", "type": "number"}, {"label": "FSA/<br>Svc Visit %", "type": "number"}, {"label": "FSA/<br>RO Cnt %", "type": "number"},
            ],
            "rows": adv4_rows,
        },
        "onTimePerf": {
            "cols": [
                {"label": "Advisor", "type": "string"}, {"label": "Location", "type": "string"},
                {"label": "Unique<br>RO Count", "type": "number"}, {"label": "ROs on<br>Time", "type": "number"},
                {"label": "ROs<br>Late", "type": "number"}, {"label": "On<br>Time %", "type": "number"}, {"label": "Late %", "type": "number"},
            ],
            "rows": ontime_rows,
        },
        "miscSales": {"cols": misc_cols, "rows": misc_rows},
        "invoiceData": {"columns": inv_columns, "rows": inv_rows},
    }


def build_all_scopes(store_codes, start_dt: date, end_dt: date, out_dir: Path, no_db=False):
    period_label = end_dt.strftime("%b %Y")
    prev_period = get_prev_period_label(end_dt)
    workdays_count = count_workdays(start_dt, end_dt)
    activity_map = parse_activity_analysis(out_dir)
    tech_classes = load_tech_classifications()
    prev_wip_map = {} if no_db else load_prev_wip_map(prev_period)
    dealer_ids = [STORE_META[sc]["dealerId"] for sc in store_codes]
    ro_reviews_by_dealer = {} if no_db else _load_ro_review_cache_from_db(dealer_ids)

    parsed_by_store = {}
    for sc in store_codes:
        parsed_by_store[sc] = parse_store_raw(sc, out_dir, ro_reviews_by_dealer=ro_reviews_by_dealer)

    scopes = [(GROUP_DEALER_ID, [parsed_by_store[sc] for sc in store_codes])]
    for sc in store_codes:
        scopes.append((STORE_META[sc]["dealerId"], [parsed_by_store[sc]]))

    docs = []
    for dealer_id, stores_list in scopes:
        non_prod = build_non_prod(stores_list, period_label, tech_classes=tech_classes)
        tech_wip = build_tech_wip(stores_list, period_label, prev_wip_map=prev_wip_map, tech_classes=tech_classes)
        wip_change_map = {(t["location"], t["techNo"]): t["change"] for t in tech_wip["technicians"]}
        tech_perf = build_technician_performance(
            stores_list,
            period_label,
            workdays_count,
            wip_change_map=wip_change_map,
            tech_classes=tech_classes,
        )
        dept_labour = build_dept_labour(stores_list, period_label, tech_perf)
        open_ro = build_open_ro(stores_list, period_label, end_dt)
        open_wty = build_open_wty(stores_list, open_ro, period_label, ref_date=end_dt)
        advisor_reports = build_advisor_reports(stores_list, activity_map, start_dt, end_dt, period_label)

        for rtype, payload in (
            ("non-prod", non_prod),
            ("tech-wip", tech_wip),
            ("technician-performance", tech_perf),
            ("dept-labour", dept_labour),
            ("open-ro", open_ro),
            ("open-wty", open_wty),
            ("advisor-reports", advisor_reports),
        ):
            docs.append({
                "reportType": rtype,
                "dealerId": dealer_id,
                "period": period_label,
                "dateStart": start_dt.isoformat(),
                "dateEnd": end_dt.isoformat(),
                "source": "eraPower",
                "data": payload,
                "updatedAt": datetime.now(timezone.utc),
            })
    return docs, parsed_by_store, period_label


# ── MONGODB FEEDER ────────────────────────────────────────────────────────────

def upsert_to_mongodb(store_codes, docs, parsed_by_store, period_label):
    mongo_uri = load_env_mongo_uri()
    client = MongoClient(mongo_uri, serverSelectionTimeoutMS=15000)
    db = client.get_default_database()

    # Ensure indexes
    db.reports.create_index([("reportType", 1), ("dealerId", 1), ("period", 1)], unique=True)
    db.dealers.create_index([("id", 1)], unique=True)
    db.wip_snapshots.create_index([("dealerId", 1), ("period", 1), ("techNo", 1)], unique=True)

    # 1. Upsert dealers
    dealer_ops = [
        UpdateOne(
            {"id": GROUP_DEALER_ID},
            {"$set": {"id": GROUP_DEALER_ID, "name": GROUP_DEALER_NAME, "isGroup": True, "updatedAt": datetime.now(timezone.utc)}},
            upsert=True,
        )
    ]
    for sc in store_codes:
        m = STORE_META[sc]
        dealer_ops.append(
            UpdateOne(
                {"id": m["dealerId"]},
                {"$set": {
                    "id": m["dealerId"],
                    "storeCode": sc,
                    "name": m["name"],
                    "shortName": m["shortName"],
                    "isGroup": False,
                    "parentId": GROUP_DEALER_ID,
                    "updatedAt": datetime.now(timezone.utc),
                }},
                upsert=True,
            )
        )
    db.dealers.bulk_write(dealer_ops)

    # 2. Upsert reports
    rep_ops = [
        UpdateOne(
            {"reportType": d["reportType"], "dealerId": d["dealerId"], "period": d["period"]},
            {"$set": d},
            upsert=True,
        )
        for d in docs
    ]
    res = db.reports.bulk_write(rep_ops)

    # 2b. Upsert monthly WIP closing snapshots per store-level technician
    wip_ops = []
    for d in docs:
        if d["reportType"] == "tech-wip" and d["dealerId"] != GROUP_DEALER_ID:
            for t in d["data"].get("technicians", []):
                wip_ops.append(
                    UpdateOne(
                        {"dealerId": d["dealerId"], "period": period_label, "techNo": str(t["techNo"])},
                        {"$set": {
                            "dealerId": d["dealerId"],
                            "period": period_label,
                            "techNo": str(t["techNo"]),
                            "techName": t.get("techName", ""),
                            "closeWipHours": float(t.get("closeWipHours", 0.0)),
                            "closeWipDollars": float(t.get("closeWipDollars", 0.0)),
                            "updatedAt": datetime.now(timezone.utc),
                        }},
                        upsert=True,
                    )
                )
    if wip_ops:
        db.wip_snapshots.bulk_write(wip_ops)

    # 3. Record sync log
    raw_counts = {
        sc: {
            "open_ros": len(parsed_by_store[sc]["open_ros"]),
            "ro_time": len(parsed_by_store[sc]["ro_time"]),
            "ero_nonprod": len(parsed_by_store[sc]["ero_nonprod"]),
            "tech_avail": len(parsed_by_store[sc]["tech_avail"]),
            "adv_perf": len(parsed_by_store[sc]["adv_perf"]["ALL"]),
        }
        for sc in store_codes
    }
    total_raw = sum(sum(v.values()) for v in raw_counts.values())
    db.sync_logs.insert_one({
        "source": "eraPower",
        "period": period_label,
        "stores": store_codes,
        "reportDocsUpserted": len(docs),
        "rawRecordsFetched": total_raw,
        "details": raw_counts,
        "status": "Synchronized",
        "syncedAt": datetime.now(timezone.utc),
    })

    print(f"\n  MongoDB '{db.name}' updated ✓")
    print(f"    dealers upserted : {len(dealer_ops)}")
    print(f"    reports upserted : {len(docs)} (matched={res.matched_count}, upserted={res.upserted_count}, modified={res.modified_count})")
    print(f"    raw ERA records  : {total_raw} -> {raw_counts}")
    client.close()


# ── MAIN ──────────────────────────────────────────────────────────────────────

def main():
    args = sys.argv[1:]
    headed = "--headed" in args
    from_cache = "--from-cache" in args
    no_db = "--no-db" in args
    skip_ro_review = "--skip-ro-review" in args
    ro_review_only = "--ro-review-only" in args
    force_ro_review = "--force-ro-review" in args
    ro_review_limit = None
    if "--ro-review-limit" in args:
        try:
            ro_review_limit = int(args[args.index("--ro-review-limit") + 1])
        except Exception:
            pass
    workers = 4
    if "--workers" in args:
        try:
            workers = max(1, int(args[args.index("--workers") + 1]))
        except Exception:
            pass

    if "--all-stores" in args:
        store_codes = list(STORE_META.keys())
    elif "--stores" in args:
        idx = args.index("--stores")
        store_codes = [s.strip().zfill(2) for s in args[idx + 1].split(",") if s.strip()]
    else:
        store_codes = ["01", "20"]

    today = date.today()
    start_dt = date(today.year, today.month, 1)
    end_dt = today

    if "--start" in args:
        start_dt = parse_era_date(args[args.index("--start") + 1]) or start_dt
    if "--end" in args:
        end_dt = parse_era_date(args[args.index("--end") + 1]) or end_dt

    # Monday of current week for Tech Available Hours
    monday = end_dt.fromordinal(end_dt.toordinal() - end_dt.weekday())
    start_str = start_dt.strftime("%d/%m/%Y")
    end_str = end_dt.strftime("%d/%m/%Y")
    week_start_str = monday.strftime("%d/%m/%Y")

    period_slug = end_dt.strftime("%Y_%m")
    out_dir = BASE_DL_DIR / period_slug

    if not from_cache and not ro_review_only:
        fetch_all_stores(store_codes, start_str, end_str, week_start_str, out_dir, headless=not headed)

    if (ro_review_only or (not from_cache and not skip_ro_review)):
        fetch_ro_reviews(
            store_codes,
            out_dir,
            headless=not headed,
            no_db=no_db,
            limit=ro_review_limit,
            workers=workers,
            force=force_ro_review,
        )

    print("\n" + "=" * 62)
    print("  Transforming ERA CSVs into ABSee report documents...")
    print("=" * 62)
    docs, parsed_by_store, period_label = build_all_scopes(store_codes, start_dt, end_dt, out_dir, no_db=no_db)
    print(f"  Built {len(docs)} report documents for period '{period_label}' ✓")

    if not no_db:
        upsert_to_mongodb(store_codes, docs, parsed_by_store, period_label)


if __name__ == "__main__":
    main()

