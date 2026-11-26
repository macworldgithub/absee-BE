"""
eraPower Inventory CSV Downloader (High-Speed Fresh Navigation Edition)
========================================================================
Naming convention:  {store_no}_{SiteName}_{MAKE}_{New|Used}.csv
Example:            01_BooranCheltenham_CHERY_New.csv

Strategy:
---------
Performs a fresh navigation for EVERY make + condition combination:
    Main Menu → Showroom → Inventory Inquiry → set dropdowns → Find → Download → Exit to Main Menu
This avoids eraPower's internal session/state bugs while running much faster.
"""

import os
import sys
import subprocess
import time
import re
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# ── CONFIGURATION ─────────────────────────────────────────────────────────────

def _load_env_val(key, default=""):
    if os.environ.get(key):
        return os.environ[key]
    here = Path(__file__).resolve().parent
    for env_path in (here / ".env.local", here / ".env", here.parent / ".env.local", here.parent / ".env"):
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == key:
                    return v.strip().strip('"').strip("'")
    return default


BASE_URL    = _load_env_val("ERA_BASE_URL", "https://c2892-erapower.pentana.cloud/base/templates/vIndependent.htm")
USERNAME    = _load_env_val("ERA_USERNAME", "")
PASSWORD    = _load_env_val("ERA_PASSWORD", "")
WORKSTATION = _load_env_val("ERA_WORKSTATION", "200")

DOWNLOAD_DIR = Path(__file__).resolve().parent / "erapower_downloads"

# Dealership rooftops (all 8 stores)
ROOFTOPS = [
    {"store": "01", "name": "BooranCheltenham",            "label": "01| Booran Cheltenham"},
    {"store": "20", "name": "CranbourneHyundai",           "label": "20| Cranbourne Hyundai"},
    {"store": "40", "name": "SouthMorangHyundai",          "label": "40| South Morang Hyundai"},
    {"store": "50", "name": "DandenongMitsubishi_Hyundai", "label": "50| Dandenong Mitsubishi & Hyundai"},
    {"store": "51", "name": "Cranbourne_MG_MITS_KIA",      "label": "51| Cranbourne MG/MITS/KIA"},
    {"store": "52", "name": "DandenongNI_KI",              "label": "52| Dandenong NI & KI"},
    {"store": "70", "name": "SouthMorangKIA",              "label": "70| South Morang KIA"},
    {"store": "90", "name": "BerwickMG_Hyundai",           "label": "90| Berwick MG & Hyundai"},
]

NEW_USED = ["New", "Used"]

CSV_EMPTY_HEADER = (
    "stock#,carline,description,fa,colour,loc,dest loc,list price,age,deal,status,open ro/po\n"
)


# ── DOM & AJAX HELPERS ────────────────────────────────────────────────────────

def wait_net(page, timeout=5000):
    try:
        page.wait_for_load_state("networkidle", timeout=timeout)
    except Exception:
        pass


def find_in_frames(page, selector, timeout_sec=5.0, must_visible=False):
    """Search page and all iframes for selector with responsive polling."""
    start = time.time()
    while time.time() - start < timeout_sec:
        for c in [page] + list(page.frames):
            try:
                loc = c.locator(selector)
                if loc.count() > 0:
                    if not must_visible or loc.first.is_visible():
                        return loc.first, c
            except Exception:
                pass
        time.sleep(0.1)
    return None, None


def install_xhr_monitor(page):
    """Inject lightweight XHR monitor across page and all frames (idempotent)."""
    for c in [page] + list(page.frames):
        try:
            c.evaluate("""() => {
                if (window.__xhrMonInstalled) return;
                window.__xhrMonInstalled = true;
                window.__xhrPending = 0;
                const origSend = XMLHttpRequest.prototype.send;
                XMLHttpRequest.prototype.send = function(...args) {
                    window.__xhrPending++;
                    this.addEventListener('loadend', () => {
                        window.__xhrPending = Math.max(0, window.__xhrPending - 1);
                    });
                    return origSend.apply(this, args);
                };
            }""")
        except Exception:
            pass


def wait_for_ajax(page, max_wait=2.5, quiet_streak=2, poll_interval=0.1):
    """
    Wait until in-flight XHRs settle.
    Returns as soon as 0 requests are pending for `quiet_streak` consecutive polls.
    """
    install_xhr_monitor(page)
    time.sleep(0.1)
    start = time.time()
    streak = 0
    while time.time() - start < max_wait:
        count = 0
        for c in [page] + list(page.frames):
            try:
                val = c.evaluate("() => window.__xhrPending ?? 0")
                count += (val or 0)
            except Exception:
                pass
        if count == 0:
            streak += 1
            if streak >= quiet_streak:
                return True
        else:
            streak = 0
        time.sleep(poll_interval)
    return False


def fire_change(el):
    """Trigger eraPower VRE lifecycle handlers and native change event."""
    try:
        el.evaluate("""(sel) => {
            if (window.VRE) {
                try { window.VRE.prefield(sel);       } catch(e) {}
                try { window.VRE.setSubmitQueue(sel); } catch(e) {}
                try { window.VRE.onChangeSelect(sel); } catch(e) {}
                try { window.VRE.postfield(sel);      } catch(e) {}
            }
            sel.dispatchEvent(new Event('change', { bubbles: true }));
            sel.blur();
        }""")
    except Exception:
        pass


def get_row_text(page, table_name):
    """Read 'Row X of Y' from the named results table."""
    for sel in [
        f"span[name='{table_name}'] #SelectedRec",
        f"#{table_name} #SelectedRec",
        "#SelectedRec",
    ]:
        el, _ = find_in_frames(page, sel, timeout_sec=0.6)
        if el:
            try:
                return el.inner_text().strip().replace('\xa0', ' ')
            except Exception:
                pass
    return ""


def parse_count(text):
    """Extract the total number of records from 'Row X of Y'."""
    m = re.search(r'of\s+(\d+)', text, re.I)
    return int(m.group(1)) if m else -1


# ── LOGIN ─────────────────────────────────────────────────────────────────────

def login(page):
    """Handle eraPower login with detached-frame protection."""
    if not USERNAME or not PASSWORD:
        raise RuntimeError("ERA_USERNAME and ERA_PASSWORD must be set in environment or absee-BE/.env.local")
    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=60000)
    wait_net(page, 4000)

    user_el, _ = find_in_frames(page, "#user, input[name='user']", timeout_sec=15)
    if not user_el:
        print("  (Already authenticated)")
        return

    print("  Entering credentials...")
    try:
        user_el.click()
    except Exception:
        pass
    user_el.fill(USERNAME)
    user_el.press("Tab")

    # eraPower triggers DefaultWks AJAX on blur which reloads the login iframe.
    # Wait for the iframe reload to settle so we don't hit a detached frame.
    time.sleep(2.5)

    # 1. After the iframe reload, verify and ensure Username is still filled!
    for _ in range(5):
        try:
            u_el, _ = find_in_frames(page, "#user, input[name='user']", timeout_sec=5)
            if u_el and u_el.is_visible():
                val = ""
                try:
                    val = u_el.input_value()
                except Exception:
                    pass
                if val.strip() != USERNAME:
                    u_el.click()
                    u_el.fill(USERNAME)
                    u_el.press("Tab")
                    time.sleep(0.2)
                break
        except Exception:
            time.sleep(0.4)

    # 2. Re-fetch password with retry in case frame detached during reload
    for _ in range(5):
        try:
            pw, _ = find_in_frames(page, "#password, input[name='password']", timeout_sec=6)
            if pw and pw.is_visible():
                pw.click()
                pw.fill(PASSWORD)
                pw.press("Tab")
                time.sleep(0.3)
                break
        except Exception:
            time.sleep(0.4)

    # 3. Re-fetch workstation with retry
    for _ in range(5):
        try:
            ws, _ = find_in_frames(page, "#idLoginWorkstation, input[name='idLoginWorkstation']", timeout_sec=6)
            if ws and ws.is_visible():
                ws.click()
                ws.press("Control+A")
                ws.press("Backspace")
                ws.fill(WORKSTATION)
                ws.press("Tab")
                time.sleep(0.3)
                break
        except Exception:
            time.sleep(0.4)

    # 4. Final safety check on username before clicking Sign In
    try:
        u_final, _ = find_in_frames(page, "#user, input[name='user']", timeout_sec=2)
        if u_final and u_final.input_value().strip() != USERNAME:
            u_final.fill(USERNAME)
    except Exception:
        pass

    # 5. Click sign in button
    for _ in range(5):
        try:
            btn, _ = find_in_frames(page, "#Button52, input[value='SIGN IN']", timeout_sec=6)
            if btn and btn.is_visible():
                btn.click()
            else:
                page.keyboard.press("Enter")
            break
        except Exception:
            time.sleep(0.5)

    time.sleep(2.0)
    wait_net(page, 15000)
    print("  Logged in ✓")


# ── ROOFTOP SWITCHER ──────────────────────────────────────────────────────────

def get_active_entity(page):
    el, _ = find_in_frames(page, "#EntityMenu", timeout_sec=2.0)
    if el:
        try:
            return el.inner_text().strip()
        except Exception:
            pass
    return ""


def _matches_store(entity_text, store):
    return bool(entity_text and re.match(rf"^\s*{re.escape(store)}\b", entity_text))


def select_rooftop(page, rooftop):
    store = rooftop["store"]
    name = rooftop["name"]
    print(f"\n{'='*62}")
    print(f"  ROOFTOP  {store} | {name}")
    print(f"{'='*62}")

    current = get_active_entity(page)
    if _matches_store(current, store):
        print(f"  ✓ Already active: {current}")
        return True

    # 1. Try JS API first
    switched = False
    for c in [page] + list(page.frames):
        try:
            ok = c.evaluate(f"""() => {{
                const id = 'STORE{store}';
                if (window.top?.container?.setCurrentEntityAction) {{
                    window.top.container.setCurrentEntityAction(id); return true;
                }}
                if (window.container?.setCurrentEntityAction) {{
                    window.container.setCurrentEntityAction(id); return true;
                }}
                return false;
            }}""")
            if ok:
                switched = True
                break
        except Exception:
            pass

    if switched:
        time.sleep(0.8)
        current = get_active_entity(page)

    # 2. UI fallback if JS API did not switch entity
    if not _matches_store(current, store):
        menu, _ = find_in_frames(page, "#EntityMenu, td#EntityMenu, [onclick*='entityMenuClick']", timeout_sec=4)
        if menu:
            menu.click()
            time.sleep(0.4)
        opt, _ = find_in_frames(page, f"#STORE{store}, div[id='STORE{store}']", timeout_sec=4)
        if opt:
            opt.click()
        time.sleep(0.8)
        current = get_active_entity(page)

    if _matches_store(current, store):
        print(f"  ✓ Active: {current}")
        return True

    print(f"  ✗ Failed to switch to store {store} (current: {current!r})")
    return False


# ── FAST BACK-AND-FORTH NAVIGATION ────────────────────────────────────────────

def _read_popup_state(page):
    """
    Inspect all frames for any eraPower popup (vPopupMessage / vPopupAction / #messageText / jQuery UI dialog).
    Returns (is_open, kind, message_text).
    """
    has_popup_frame = False
    msg_text = ""
    has_ui_dialog = False

    for c in [page] + list(page.frames):
        try:
            url = (c.url or "").lower()
            if "vpopupmessage" in url or "vpopupaction" in url:
                has_popup_frame = True
            res = c.evaluate("""() => {
                const msgEl = document.getElementById('messageText');
                const msg = msgEl ? (msgEl.innerText || msgEl.textContent || '').replace(/\\u00a0/g, ' ').trim() : '';

                const isVisible = (el) => {
                    if (!el) return false;
                    const st = window.getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                };

                const dialogs = Array.from(document.querySelectorAll(
                    ".ui-dialog, [role='dialog'], .modal, div[id*='Dialog'], div[id*='Modal']"
                )).filter(isVisible);

                let dlgText = '';
                if (dialogs.length > 0) {
                    dlgText = dialogs.map(d => (d.innerText || d.textContent || '').trim()).join(' | ');
                }

                const bodyText = (document.body ? (document.body.innerText || '') : '').replace(/\\u00a0/g, ' ');
                const lowBody = bodyText.toLowerCase();
                const isAdmin = lowBody.includes('this software is optional') || lowBody.includes('eranet administration');

                return { msg, dlgText, hasDlg: dialogs.length > 0, isAdmin };
            }""")
            if res:
                if res.get("msg"):
                    msg_text = res["msg"]
                    has_popup_frame = True
                if res.get("hasDlg"):
                    has_ui_dialog = True
                    if not msg_text and res.get("dlgText"):
                        msg_text = res["dlgText"]
                if res.get("isAdmin"):
                    has_ui_dialog = True
                    if not msg_text:
                        msg_text = "ERAnet Administration"
        except Exception:
            pass

    if not has_popup_frame and not has_ui_dialog:
        return False, None, ""

    low = msg_text.lower()
    if any(k in low for k in ("no stock", "no records", "search criteria", "no matching", "not found")):
        kind = "no_stock"
    elif "this software is optional" in low or "eranet administration" in low:
        kind = "admin_warning"
    else:
        kind = "popup_modal"

    return True, kind, msg_text


def _click_popup_ok_across_frames(page):
    """
    Click OK / Close / Cancel on any open eraPower popup across all frames
    (handles vPopupAction.htm sibling iframe as well as same-frame dialogs).
    """
    # 1. Prefer vPopupAction frames first (eraPower's standard popup action bar)
    frames = [page] + list(page.frames)
    ordered = sorted(
        frames,
        key=lambda f: 0 if "vpopupaction" in (getattr(f, "url", "") or "").lower() else 1,
    )

    for c in ordered:
        # Try Playwright selectors for eraPower's action bar & standard buttons
        for sel in [
            "div[action='OK']",
            "#But0[action='OK']",
            "span#caption:text-is('OK')",
            ".ActUpFocusCaption:text-is('OK')",
            "div[action='Close']",
            "div[action='Cancel']",
            "button:has-text('OK')",
            "input[value='OK']",
            ".ui-dialog-titlebar-close",
        ]:
            try:
                loc = c.locator(sel)
                if loc.count() > 0 and loc.first.is_visible():
                    try:
                        loc.first.click(force=True, timeout=1000)
                    except Exception:
                        loc.first.evaluate("el => el.click()")
                    return True
            except Exception:
                pass

    # 2. JS fallback across all frames (specifically checking innermost visible OK/Close element)
    for c in ordered:
        try:
            clicked = c.evaluate("""() => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const st = window.getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                };

                const actionOk = document.querySelector("div[action='OK'], div[action='Close'], div[action='Cancel']");
                if (isVisible(actionOk)) {
                    actionOk.click();
                    return true;
                }

                const candidates = Array.from(document.querySelectorAll(
                    "button, input[type='button'], input[type='submit'], a, div, span"
                )).filter(isVisible);

                for (const label of ['ok', 'okay', 'close', 'yes']) {
                    const match = candidates.find(el => {
                        const txt = (el.value || el.innerText || el.textContent || '').replace(/\\u00a0/g, ' ').trim().toLowerCase();
                        if (txt !== label) return false;
                        return !Array.from(el.children).some(ch => {
                            const ct = (ch.value || ch.innerText || ch.textContent || '').replace(/\\u00a0/g, ' ').trim().toLowerCase();
                            return ct === label && isVisible(ch);
                        });
                    });
                    if (match) {
                        match.click();
                        return true;
                    }
                }
                return false;
            }""")
            if clicked:
                return True
        except Exception:
            pass

    return False


def dismiss_in_page_modal(page, retries=5):
    """
    Dynamically detect and dismiss ANY visible eraPower in-page modal across all frames
    (including vPopupMessage.htm + sibling vPopupAction.htm, admin warnings, or future error popups).
    Returns (kind, message) if a modal was seen/dismissed, else (None, "").
    """
    first_kind = None
    first_msg = ""

    for _ in range(retries):
        is_open, kind, msg = _read_popup_state(page)
        if not is_open:
            break
        if not first_kind:
            first_kind = kind
            first_msg = msg

        clicked = _click_popup_ok_across_frames(page)
        if not clicked:
            try:
                page.keyboard.press("Enter")
            except Exception:
                pass
        time.sleep(0.3)

    return first_kind, first_msg


def dismiss_admin_warning_if_open(page):
    """Backwards-compatible wrapper that dismisses any open eraPower in-page modal."""
    kind, _ = dismiss_in_page_modal(page)
    return bool(kind)


def _is_in_inventory_inquiry(page):
    """Return True if Inventory Inquiry (#selNewUsed) is currently open and visible."""
    el, _ = find_in_frames(page, "#selNewUsed, select[name='selNewUsed']", timeout_sec=0.25, must_visible=True)
    return bool(el)


def _is_in_showroom_menu(page):
    """Return True if Showroom submenu (StockInquiry tile) is currently open and visible."""
    el, _ = find_in_frames(
        page,
        "span[xmlid='StockInquiry'], img[src*='StockInquirySearch']",
        timeout_sec=0.25,
        must_visible=True,
    )
    return bool(el)


def _wait_until_gone(check_fn, timeout_sec=3.5):
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if not check_fn():
            return True
        time.sleep(0.15)
    return not check_fn()


def ensure_session(page, rooftop=None):
    """
    Ensure eraPower is still logged in and not on about:blank.
    If the session exited or dropped to about:blank, re-login and re-select rooftop.
    """
    url = (page.url or "").lower()
    active_entity = get_active_entity(page)
    in_inv = _is_in_inventory_inquiry(page)

    if url.startswith("about:") or (not active_entity and not in_inv):
        print("  [Session lost / about:blank — recovering session...]", flush=True)
        login(page)
        if rooftop:
            select_rooftop(page, rooftop)
        return True
    return False


def exit_once(page):
    """
    Click Exit strictly (Inventory Inquiry -> Showroom, or Showroom -> Main Menu).
    Strictly avoids #But1 so the Administration tile is never clicked!
    """
    dismiss_in_page_modal(page)

    # 1. Strict selector search across frames
    btn, _ = find_in_frames(
        page,
        "div[action='Exit'], span#caption:has-text('Exit'), .ActUpButtonCaption:has-text('Exit'), button:has-text('Exit')",
        timeout_sec=2.5
    )
    if btn:
        try:
            btn.click(timeout=2000)
            time.sleep(0.3)
            return True
        except Exception:
            dismiss_in_page_modal(page)
            try:
                btn.click(force=True, timeout=1500)
                time.sleep(0.3)
                return True
            except Exception:
                pass

    # 2. Strict JavaScript search across frames
    for c in [page] + list(page.frames):
        try:
            ok = c.evaluate("""() => {
                const spans = Array.from(document.querySelectorAll("span#caption, .ActUpButtonCaption"));
                const ex = spans.find(s => s.textContent.trim().toLowerCase() === 'exit');
                if (ex) {
                    (ex.closest("div[action='Exit']") || ex.closest(".ActUpButton") || ex).click();
                    return true;
                }
                const divExit = document.querySelector("div[action='Exit']");
                if (divExit) { divExit.click(); return true; }
                return false;
            }""")
            if ok:
                time.sleep(0.3)
                return True
        except Exception:
            pass

    time.sleep(0.2)
    return False


def exit_to_main(page):
    """
    Safely exit Inventory Inquiry -> Showroom -> Main Menu without ever clicking
    Exit on Main Menu (which would log out to about:blank).
    """
    dismiss_in_page_modal(page)

    # 1. Exit Inventory Inquiry -> Showroom (wait until #selNewUsed actually closes)
    for _ in range(2):
        if not _is_in_inventory_inquiry(page):
            break
        exit_once(page)
        _wait_until_gone(lambda: _is_in_inventory_inquiry(page), timeout_sec=3.5)
        dismiss_in_page_modal(page)

    # 2. Exit Showroom -> Main Menu (ONLY if Showroom submenu is actually open)
    time.sleep(0.25)
    for _ in range(2):
        if not _is_in_showroom_menu(page):
            break
        exit_once(page)
        _wait_until_gone(lambda: _is_in_showroom_menu(page), timeout_sec=3.5)
        dismiss_in_page_modal(page)


def _enter_inventory_steps(page):
    dismiss_in_page_modal(page)

    # 1. Click Showroom (if not already in Showroom submenu)
    if not _is_in_showroom_menu(page):
        for sel in [
            "span[xmlid='ShowrMenu']",
            "img[src*='flaticonShowroom']",
            "#item2",
            "span.MenuItem:has-text('Showroom')",
            "text=Showroom"
        ]:
            el, _ = find_in_frames(page, sel, timeout_sec=2.0, must_visible=True)
            if el:
                try:
                    el.click(timeout=2000)
                    break
                except Exception:
                    pass
        # Wait for StockInquiry tile to appear
        find_in_frames(
            page,
            "span[xmlid='StockInquiry'], img[src*='StockInquirySearch']",
            timeout_sec=3.5,
            must_visible=True,
        )
        dismiss_in_page_modal(page)

    # 2. Click Inventory Inquiry
    for sel in [
        "span[xmlid='StockInquiry']",
        "img[src*='StockInquirySearch']",
        "span.MenuItem:has-text('Inventory Inquiry')",
        "text=Inventory Inquiry"
    ]:
        el, _ = find_in_frames(page, sel, timeout_sec=2.0, must_visible=True)
        if el:
            try:
                el.click(timeout=2000)
                break
            except Exception:
                pass
    time.sleep(0.3)
    dismiss_in_page_modal(page)
    el, _ = find_in_frames(page, "#selNewUsed, select[name='selNewUsed']", timeout_sec=6.0, must_visible=True)
    return bool(el)


def go_to_inventory_fresh(page, rooftop=None):
    """
    Main Menu -> Showroom -> Inventory Inquiry.
    Self-heals if the session dropped or landed on about:blank.
    """
    ensure_session(page, rooftop)

    if _is_in_inventory_inquiry(page):
        exit_to_main(page)

    if _enter_inventory_steps(page):
        return True

    # Self-heal once via full reload + login + rooftop switch
    print("  [Inventory screen did not open — recovering session...]", flush=True)
    login(page)
    if rooftop:
        select_rooftop(page, rooftop)
    return _enter_inventory_steps(page)

# ── DROPDOWN SETTERS ──────────────────────────────────────────────────────────

def set_new_used(page, value):
    """Set New/Used condition in #selNewUsed."""
    el, _ = find_in_frames(page, "#selNewUsed, select[name='selNewUsed']", timeout_sec=5.0)
    if not el:
        return False

    try:
        curr = el.evaluate("s => s.value")
        if curr == value:
            return True
    except Exception:
        pass

    try:
        el.select_option(value=value)
    except Exception:
        try:
            el.select_option(label=value)
        except Exception:
            pass

    fire_change(el)
    # PostNewUsed repopulates makes
    wait_for_ajax(page, max_wait=2.5)
    return True


def get_makes(page):
    """Read available makes dynamically from #selMakeInventory."""
    el, _ = find_in_frames(page, "#selMakeInventory, select[name='selMakeInventory']", timeout_sec=5)
    if not el:
        return []
    try:
        return el.evaluate("""sel => Array.from(sel.options)
            .filter(o => o.value && o.value.trim() !== '')
            .map(o => {
                const text = (o.text || '').trim();
                const parts = text.split('-');
                const code = parts.length > 1
                    ? parts.slice(1).join('-').trim().replace(/[^A-Za-z0-9]/g, '')
                    : o.value.trim();
                return { val: o.value.trim(), code: code || o.value.trim(), label: text };
            })""")
    except Exception:
        return []


def set_make(page, make_val, make_code):
    """Select make in #selMakeInventory and trigger PostMake."""
    el, _ = find_in_frames(page, "#selMakeInventory, select[name='selMakeInventory']", timeout_sec=5)
    if not el:
        return False

    selected = False
    try:
        el.select_option(value=make_val)
        selected = True
    except Exception:
        try:
            el.select_option(label=make_code)
            selected = True
        except Exception:
            pass

    if not selected:
        return False

    # Trigger eraPower handlers + PostMake
    try:
        el.evaluate("""(sel) => {
            if (window.VRE) {
                try { window.VRE.prefield(sel);       } catch(e) {}
                try { window.VRE.setSubmitQueue(sel); } catch(e) {}
                try { window.VRE.onChangeSelect(sel); } catch(e) {}
                try { window.VRE.postfield(sel);      } catch(e) {}
            }
            if (window.VSC?.PostMake) {
                try { window.VSC.PostMake('Inventory'); } catch(e) {}
            }
            sel.dispatchEvent(new Event('change', { bubbles: true }));
            sel.blur();
        }""")
    except Exception:
        pass

    wait_for_ajax(page, max_wait=2.5)
    return True


def set_location_all(page):
    """Ensure Location is set to 'All' without redundant triggers."""
    el, _ = find_in_frames(page, "#selLocation, select[name='selLocation']", timeout_sec=3)
    if not el:
        return
    try:
        if el.evaluate("s => s.value") == "All":
            return
    except Exception:
        pass

    try:
        el.select_option(value="All")
    except Exception:
        try:
            el.select_option(label="All")
        except Exception:
            return
    fire_change(el)
    time.sleep(0.1)


# ── FIND & RESULTS ────────────────────────────────────────────────────────────

def click_find(page, table_name, dialog_tracker):
    """
    Click Find button (#But0).
    - Instantly returns ("Row 0 of 0", 0) if a JS alert dialog OR an in-page 'No stock numbers found' modal appears.
    - Waits for MutationObserver or text change from text_before to confirm the server query finished.
    """
    dialog_tracker["occurred"] = False
    dialog_tracker["message"] = ""
    dismiss_in_page_modal(page)

    # Snapshot the text before clicking Find so we don't prematurely exit on pre-existing placeholder text
    text_before = get_row_text(page, table_name)

    for c in [page] + list(page.frames):
        try:
            c.evaluate(f"""() => {{
                window.__tableRefreshed = false;
                const node =
                    document.querySelector("span[name='{table_name}']") ||
                    document.getElementById('{table_name}');
                if (node) {{
                    const obs = new MutationObserver(() => {{
                        window.__tableRefreshed = true;
                        obs.disconnect();
                    }});
                    obs.observe(node, {{ childList: true, subtree: true, characterData: true }});
                }}
            }}""")
        except Exception:
            pass

    find_btn, _ = find_in_frames(page, "#But0, div[action='Find']", timeout_sec=3.5)
    if not find_btn:
        print("[Find btn missing]", end=" ", flush=True)
        return "", 0

    try:
        find_btn.click(timeout=2000)
    except Exception:
        try:
            find_btn.evaluate("b => b.click()")
        except Exception:
            print("[Find click failed]", end=" ", flush=True)
            return "", 0

    # Poll loop for eraPower query to complete
    deadline = time.time() + 12.0
    refreshed = False
    while time.time() < deadline:
        time.sleep(0.1)

        # 1a. Native JS dialog triggered (0 records)
        if dialog_tracker["occurred"]:
            msg = dialog_tracker["message"]
            print(f"[0 records (dialog: {msg!r})]", end=" ", flush=True)
            return "Row 0 of 0", 0

        # 1b. Any eraPower in-page modal triggered (e.g. vPopupMessage "No stock numbers found..." or future error popups)
        modal_kind, modal_msg = dismiss_in_page_modal(page)
        if modal_kind in ("no_stock", "popup_modal"):
            label = modal_msg or modal_kind
            print(f"[0 records (popup: {label!r})]", end=" ", flush=True)
            return "Row 0 of 0", 0

        # 2. MutationObserver triggered (table refreshed by eraPower)
        for c in [page] + list(page.frames):
            try:
                if c.evaluate("() => window.__tableRefreshed ?? false"):
                    refreshed = True
                    break
            except Exception:
                pass
        if refreshed:
            break

        # 3. Row count text changed from text_before
        cur_text = get_row_text(page, table_name)
        if cur_text and cur_text != text_before:
            refreshed = True
            break

    if dialog_tracker["occurred"]:
        return "Row 0 of 0", 0

    modal_kind, modal_msg = dismiss_in_page_modal(page)
    if modal_kind in ("no_stock", "popup_modal"):
        label = modal_msg or modal_kind
        print(f"[0 records (popup: {label!r})]", end=" ", flush=True)
        return "Row 0 of 0", 0

    # If the table did not refresh with new results, 0 records exist
    if not refreshed:
        print("[0 records]", end=" ", flush=True)
        return "Row 0 of 0", 0

    # Wait for AJAX + brief stabilization so eraPower renders rows and enables Export button
    wait_for_ajax(page, max_wait=2.0)
    time.sleep(0.4)

    modal_kind, modal_msg = dismiss_in_page_modal(page)
    if modal_kind in ("no_stock", "popup_modal"):
        label = modal_msg or modal_kind
        print(f"[0 records (popup: {label!r})]", end=" ", flush=True)
        return "Row 0 of 0", 0

    row_text = get_row_text(page, table_name)
    count = parse_count(row_text)
    if count == -1:
        for _ in range(8):
            time.sleep(0.2)
            modal_kind, modal_msg = dismiss_in_page_modal(page)
            if modal_kind in ("no_stock", "popup_modal"):
                label = modal_msg or modal_kind
                print(f"[0 records (popup: {label!r})]", end=" ", flush=True)
                return "Row 0 of 0", 0
            row_text = get_row_text(page, table_name)
            count = parse_count(row_text)
            if count != -1:
                break
    if count == -1:
        count = 0

    print(f"[{row_text or f'0 of {count}'}]", end=" ", flush=True)
    return row_text, count


# ── CSV DOWNLOAD ──────────────────────────────────────────────────────────────

def download_csv(page, store, site, make_code, nu_code, total_records):
    """
    Save CSV for the make & condition.
    - If total_records == 0: writes empty CSV header immediately (zero overhead).
    - If total_records > 0: clicks table export icon and saves the file.
    """
    filename = f"{store}_{site}_{make_code}_{nu_code}.csv"
    dest = DOWNLOAD_DIR / filename
    table_name = "dtbNewResults" if nu_code == "New" else "dtbUsedResults"

    if total_records == 0:
        dest.write_text(CSV_EMPTY_HEADER, encoding="utf-8")
        print(f"→ Saved (0 records) {filename}")
        return True

    # Locate export button in the active table
    exp_btn = None
    for sel in [
        f"span[name='{table_name}'] img#Exp",
        f"#{table_name} img#Exp",
        f"span[name='{table_name}'] img[name='Exp']",
        f"span[name='{table_name}'] .TableExportUpButton",
        f"#{table_name} .TableExportUpButton",
    ]:
        exp_btn, _ = find_in_frames(page, sel, timeout_sec=4.0)
        if exp_btn:
            break

    if not exp_btn:
        print(f"✗ Export button not found ({filename})")
        return False

    for attempt in range(1, 3):
        try:
            dismiss_in_page_modal(page)
            with page.expect_download(timeout=30000) as dl_info:
                if attempt == 1:
                    try:
                        exp_btn.click(force=True)
                    except Exception:
                        exp_btn.evaluate("e => e.click()")
                else:
                    exp_btn.evaluate("e => e.click()")
            dl = dl_info.value
            dl.save_as(str(dest.resolve()))
            try:
                dl.delete()
            except Exception:
                pass
            print(f"→ Saved ({total_records} records) {filename}")
            time.sleep(0.2)
            return True
        except Exception as e:
            kind, msg = dismiss_in_page_modal(page)
            if kind == "no_stock":
                dest.write_text(CSV_EMPTY_HEADER, encoding="utf-8")
                print(f"→ Saved (0 records; popup: {msg!r}) {filename}")
                return True
            if attempt == 1:
                print(f"[download retry: {e}]", end=" ", flush=True)
                time.sleep(1.0)
            else:
                print(f"✗ Download failed: {e}")
                return False


# ── CORE LOOP: HIGH-SPEED FRESH NAVIGATION PER MAKE ───────────────────────────

def run_rooftop(page, rooftop, dialog_tracker, skip_existing=False):
    """
    Process a rooftop by performing a high-speed FRESH navigation for every make:
      1. Switch rooftop.
      2. Quick pass to read available makes for New & Used.
      3. For every make:
         Main Menu → Showroom → Inventory Inquiry → set dropdowns → Find → Download → Exit to Main
    """
    store = rooftop["store"]
    site  = rooftop["name"]

    if not select_rooftop(page, rooftop):
        print(f"  ✗ Skipping store {store} because rooftop switch failed")
        return

    # First pass: Fast discovery of available makes for each condition (~3s total)
    make_map = {}
    for nu in NEW_USED:
        print(f"\n  Checking makes for {nu} …")
        go_to_inventory_fresh(page, rooftop)
        if not set_new_used(page, nu):
            print(f"  ✗ Could not set {nu}")
            make_map[nu] = []
        else:
            makes = get_makes(page)
            make_map[nu] = makes
            print(f"  Makes ({nu}): {[m['code'] for m in makes]}")
        exit_to_main(page)

    # Second pass: High-speed fresh navigation per make + condition
    for nu in NEW_USED:
        table_name = "dtbNewResults" if nu == "New" else "dtbUsedResults"
        makes = make_map.get(nu, [])
        if not makes:
            print(f"\n  No makes for {nu} — skipping")
            continue

        for make in makes:
            make_val  = make["val"]
            make_code = make["code"]
            filename  = f"{store}_{site}_{make_code}_{nu}.csv"

            # Skip only when --resume is passed
            if skip_existing and (DOWNLOAD_DIR / filename).exists():
                print(f"  ✓ Already exists — skip: {filename}")
                continue

            print(f"\n  → {nu} / {make_code} … ", end="", flush=True)

            try:
                # 1. Fresh navigation into Inventory Inquiry (clears eraPower state)
                go_to_inventory_fresh(page, rooftop)

                # 2. Set Condition (New / Used)
                if not set_new_used(page, nu):
                    # One self-healing retry
                    exit_to_main(page)
                    go_to_inventory_fresh(page, rooftop)
                    if not set_new_used(page, nu):
                        print("✗ Condition not set")
                        exit_to_main(page)
                        continue

                # 3. Set Make
                if not set_make(page, make_val, make_code):
                    print("✗ Make not set")
                    exit_to_main(page)
                    continue

                # 4. Set Location = All
                set_location_all(page)

                # 5. Find + wait for refresh (instant on dialog)
                row_text, count = click_find(page, table_name, dialog_tracker)

                # 6. Download CSV (or write 0-record file)
                download_csv(page, store, site, make_code, nu, count)

                # 7. Exit back to Main Menu for the next fresh cycle
                exit_to_main(page)

            except PWTimeout:
                print("✗ Timeout")
                try:
                    exit_to_main(page)
                except Exception:
                    pass
            except Exception as e:
                print(f"✗ {e}")
                try:
                    exit_to_main(page)
                except Exception:
                    pass


# ── DATABASE SYNC (UPSERT CSVs TO MONGODB) ────────────────────────────────────

def sync_to_db():
    """Run the NestJS CSV importer (`npm run seed`) to upsert all CSVs into MongoDB."""
    repo_root = Path(__file__).resolve().parent
    print("\n" + "=" * 62)
    print("  Syncing downloaded CSVs to MongoDB (upsert)...")
    print("=" * 62)
    res = subprocess.run(
        "npm run seed",
        cwd=str(repo_root),
        shell=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"MongoDB sync (`npm run seed`) failed with exit code {res.returncode}")
    print("  MongoDB upsert sync complete ✓")


# ── MAIN ──────────────────────────────────────────────────────────────────────

def main():
    DOWNLOAD_DIR.mkdir(exist_ok=True)
    args = set(sys.argv[1:])
    headless = "--headless" in args
    skip_existing = "--resume" in args
    no_sync = "--no-sync" in args
    pause_on_exit = "--pause" in args

    # Only run enabled rooftops from the config
    rooftops_to_run = ROOFTOPS

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            downloads_path=str(DOWNLOAD_DIR.resolve()),
            args=["--start-maximized"],
            slow_mo=0,  # Native speed execution
        )
        ctx  = browser.new_context(accept_downloads=True, viewport={"width": 1600, "height": 900})
        page = ctx.new_page()

        # Track dialogs in real-time
        dialog_tracker = {"occurred": False, "message": ""}

        def on_dialog(d):
            dialog_tracker["occurred"] = True
            dialog_tracker["message"] = d.message
            d.accept()

        page.on("dialog", on_dialog)

        print("=" * 62)
        print("  eraPower Inventory Downloader (High-Speed Fresh Navigation)")
        print(f"  Target stores ({len(rooftops_to_run)}): {[r['store'] for r in rooftops_to_run]}")
        print("=" * 62)

        login(page)

        for rooftop in rooftops_to_run:
            try:
                run_rooftop(page, rooftop, dialog_tracker, skip_existing=skip_existing)
            except Exception as e:
                print(f"\n  ✗ Error on {rooftop['store']}: {e}")
                try:
                    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)
                    time.sleep(1.0)
                except Exception:
                    pass

        print("\n" + "=" * 62)
        print(f"  All done! Files saved to: {DOWNLOAD_DIR.resolve()}")
        print("=" * 62)
        if pause_on_exit:
            input("\n  Press ENTER to close browser … ")
        browser.close()

    if not no_sync:
        sync_to_db()


if __name__ == "__main__":
    main()