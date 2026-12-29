# -*- coding: utf-8 -*-
"""나이스 간편 복무·출장 통합 상신 엔진 (QuickBokmu_engine.py)

조퇴, 외출, 지각, 병가 및 관내/관외 출장을 나이스 업무포털에 원클릭으로 상신합니다.
- 외부 Google API 등 불필요한 의존성을 제거한 완전 독립형 엔진
- 사용자별 데이터(설정, 일과표, 크롬 프로필, 증빙 캡처)를 %LOCALAPPDATA%\neis-automation 에 격리 저장
- 복무: 개인근무상황관리 (조퇴·외출·지각·병가)
- 출장: 개인출장관리 (관내·관외 출장, 단시간 출장 일수 자동보정)
- 결재선: 지정된 프리셋 자동 매핑 및 상신 확인 팝업 처리
"""
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import keyring
from playwright.async_api import async_playwright, Page

# PyInstaller 실행 환경 및 일반 파이썬 실행 환경 모두 대응
if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "neis-automation"
DATA_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = DATA_DIR / "teacher_config.json"
SCHEDULE_FILE = DATA_DIR / "schedule.json"
HISTORY_FILE = DATA_DIR / "history.json"
PROFILE_DIR = DATA_DIR / "chrome_profile_quickbokmu"
SCREENSHOT_DIR = DATA_DIR / "screenshots"
SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

KEYRING_SERVICE = "neis-automation"

OFFICE_NEIS_URLS = {
    "대전광역시교육청": "https://dje.neis.go.kr/jsp/main.jsp",
    "서울특별시교육청": "https://sen.neis.go.kr/jsp/main.jsp",
    "부산광역시교육청": "https://pen.neis.go.kr/jsp/main.jsp",
    "대구광역시교육청": "https://dge.neis.go.kr/jsp/main.jsp",
    "인천광역시교육청": "https://ice.neis.go.kr/jsp/main.jsp",
    "광주광역시교육청": "https://gen.neis.go.kr/jsp/main.jsp",
    "울산광역시교육청": "https://use.neis.go.kr/jsp/main.jsp",
    "세종특별자치시교육청": "https://sje.neis.go.kr/jsp/main.jsp",
    "경기도교육청": "https://goe.neis.go.kr/jsp/main.jsp",
    "강원특별자치도교육청": "https://kwe.neis.go.kr/jsp/main.jsp",
    "충청북도교육청": "https://cbe.neis.go.kr/jsp/main.jsp",
    "충청남도교육청": "https://cne.neis.go.kr/jsp/main.jsp",
    "전북특별자치도교육청": "https://jbe.neis.go.kr/jsp/main.jsp",
    "전라남도교육청": "https://jne.neis.go.kr/jsp/main.jsp",
    "경상북도교육청": "https://gbe.neis.go.kr/jsp/main.jsp",
    "경상남도교육청": "https://gne.neis.go.kr/jsp/main.jsp",
    "제주특별자치도교육청": "https://jje.neis.go.kr/jsp/main.jsp",
}

DEFAULT_CONFIG = {
    "neis_url": "https://dje.neis.go.kr/jsp/main.jsp",
    "cert_name": "",
    "contact": "",
    "approval_line": "조퇴",
    "approval_line_leave": "휴가",
    "approval_line_special": "휴가",
    "approval_line_overtime": "조퇴",
    "approval_line_41": "연구",
    "approval_line_in": "출장",
    "approval_line_out": "출장",
}

DEFAULT_SCHEDULE = {
    "work_start": "08:00",
    "work_end": "16:00",
    "lunch_start": "12:10",
    "lunch_end": "13:00",
    "periods": {
        "1교시 후": "09:00",
        "2교시 후": "10:00",
        "3교시 후": "11:10",
        "4교시 후": "12:10",
        "5교시 후": "14:00",
        "6교시 후": "15:00",
        "7교시 후": "16:00",
    },
}

LOAD_OVERLAY = ".isloading-overlay, [class*='isloading'], [class*='loading-overlay'], .blockUI"
NOTICE_MARK = "전달사항내용조회"
NOTICE_SKIP_LABEL = "일주일 창 열지 않음"
_NOTICE_STILL_OPEN = f'[role="checkbox"][aria-label="{NOTICE_SKIP_LABEL}"]:visible'


def load_config_safe() -> dict:
    """설정 파일이 없거나 일부 키가 빠져도 안전하게 로드"""
    data = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
                if "approval_line_leave" not in loaded and loaded.get("approval_line_special"):
                    data["approval_line_leave"] = loaded["approval_line_special"]
        except Exception:
            pass
    return data


def save_config_safe(data: dict) -> None:
    """기존 teacher_config.json의 다른 키(학년/반/캘린더 등)를 보존하면서 안전하게 저장"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    merged = {}
    if CONFIG_FILE.exists():
        try:
            existing = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                merged.update(existing)
        except Exception:
            pass
    merged.update(data)
    tmp = CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_FILE)


def load_schedule() -> dict:
    """일과표 로드: 사용자 LocalAppData -> 앱 배포 폴더 동봉본 -> 기본값 순서"""
    base = json.loads(json.dumps(DEFAULT_SCHEDULE))
    bundled_file = APP_DIR / "schedule.json"

    source_file = SCHEDULE_FILE if SCHEDULE_FILE.exists() else (bundled_file if bundled_file.exists() else None)
    if source_file:
        try:
            loaded = json.loads(source_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for k in ("work_start", "work_end", "lunch_start", "lunch_end"):
                    if k in loaded and isinstance(loaded[k], str):
                        base[k] = loaded[k]
                if isinstance(loaded.get("periods"), dict):
                    base["periods"].update(loaded["periods"])
        except Exception:
            pass
        # 최초 실행 시 배포 폴더에 동봉된 학교 일과표를 사용자 영역으로 복사
        if source_file == bundled_file and not SCHEDULE_FILE.exists():
            try:
                save_schedule(base)
            except Exception:
                pass
    return base


def save_schedule(schedule_data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SCHEDULE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(schedule_data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SCHEDULE_FILE)


def load_history() -> dict:
    """과거 상신 기록 및 필드별 최근 사용 문구 로드"""
    default_hist = {"recent_phrases": {}, "records": []}
    if HISTORY_FILE.exists():
        try:
            loaded = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                default_hist["recent_phrases"] = loaded.get("recent_phrases", {}) or {}
                default_hist["records"] = loaded.get("records", []) or []
        except Exception:
            pass
    return default_hist


def save_history(hist: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, HISTORY_FILE)


def record_submission_history(task_type: str, params: dict) -> dict:
    """상신/연습 완료 시 최근 사용 문구와 상신 이력을 history.json에 누적 저장"""
    hist = load_history()
    rp = hist.setdefault("recent_phrases", {})

    def push_phrase(key: str, val: str):
        val = (val or "").strip()
        if not val:
            return
        lst = [x for x in rp.get(key, []) if x != val]
        lst.insert(0, val)
        rp[key] = lst[:15]

    reason = params.get("reason", "")
    place = params.get("place", "")
    if task_type == "복무":
        push_phrase("bokmu_reason", reason)
    elif task_type == "초과근무":
        push_phrase("ot_reason", reason)
    elif task_type == "41조연수":
        push_phrase("f41_reason", reason)
        push_phrase("f41_place", place)
    elif task_type == "출장":
        push_phrase("chuljang_reason", reason)
        push_phrase("chuljang_place", place)
    elif task_type == "특별휴가":
        push_phrase("sp_reason", reason)

    s_date = params.get("start_date") or params.get("date", "")
    e_date = params.get("end_date") or s_date
    period = s_date if s_date == e_date else f"{s_date}~{e_date}"
    time_str = f"{params.get('start_hm', '')}~{params.get('end_hm', '')}" if params.get("start_hm") else "종일"

    rec = {
        "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "task_type": task_type,
        "kind": params.get("kind", task_type),
        "period": period,
        "time": time_str,
        "place": place,
        "reason": reason,
        "approval_line": params.get("approval_line", ""),
        "dry_run": bool(params.get("dry_run", False)),
    }
    if task_type == "출장":
        rec["no_travel_fee"] = bool(params.get("no_travel_fee", False))
        rec["gov_car"] = bool(params.get("gov_car", False))
    records = hist.setdefault("records", [])
    records.insert(0, rec)
    hist["records"] = records[:50]
    save_history(hist)
    return hist


def round_to_step(hm: str, step: int = 5) -> str:
    h, m = map(int, hm.split(":"))
    m = round(m / step) * step
    if m == 60:
        m = 0
        h = (h + 1) % 24
    return f"{h:02d}:{m:02d}"


def add_minutes_hm(hm: str, delta_min: int) -> str:
    h, m = map(int, hm.split(":"))
    total = max(0, min(23 * 60 + 55, h * 60 + m + delta_min))
    return round_to_step(f"{total // 60:02d}:{total % 60:02d}")


async def wait_overlay(page: Page, timeout: int = 15000):
    t0 = time.time()
    while (time.time() - t0) * 1000 < timeout:
        try:
            count = await page.evaluate("""(s) => {
                return [...document.querySelectorAll(s)].filter(e => {
                    const st = getComputedStyle(e);
                    if (st.display === 'none' || st.visibility === 'hidden') return false;
                    if (parseFloat(st.opacity === '' ? '1' : st.opacity) === 0) return false;
                    if (st.pointerEvents === 'none') return false;
                    const r = e.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }).length;
            }""", LOAD_OVERLAY)
            if count == 0:
                return
        except Exception:
            return
        await page.wait_for_timeout(200)


async def auto_login(page: Page, cert_name: str, cert_password: str, log_cb=None, wait_ms: int = 8000):
    """인증서 자동 로그인 (독립 내장형)"""
    def cb(msg):
        if log_cb:
            log_cb(msg)

    try:
        await page.wait_for_selector("text=로그아웃", timeout=3000)
        cb("✅ 이미 로그인되어 있습니다.")
        return
    except Exception:
        pass

    try:
        btn = page.get_by_role("button", name="인증서 로그인")
        await btn.wait_for(timeout=wait_ms)
        await btn.click()
        cb("🔐 인증서 로그인 창 여는 중...")

        if cert_name:
            try:
                cert = page.locator(f"xpath=//div[contains(@title,'{cert_name}')]").first
                await cert.wait_for(timeout=5000)
                await cert.click()
                cb(f"🔐 인증서 '{cert_name}' 선택 완료")
            except Exception:
                pass

        if cert_password:
            pwd = page.get_by_role("textbox", name="인증서 암호 입력필드")
            await pwd.wait_for(timeout=8000)
            await pwd.fill(cert_password)
            await pwd.press("Enter")
            cb("🔐 인증서 암호 자동 입력 완료. 로그인 대기 중...")
        else:
            cb("⚠️ 저장된 인증서 암호가 없습니다. 브라우저에서 직접 로그인해 주세요.")
    except Exception as e:
        cb(f"⚠️ 자동 로그인 실패 ({str(e)[:60]}). 브라우저에서 직접 로그인해 주세요.")


async def dismiss_notice_popup(page: Page, timeout: int = 2500, rounds: int = 3) -> bool:
    """로그인 직후 뜨는 나이스 공지 팝업 닫기"""
    closed_any = False
    for i in range(rounds):
        popup = page.locator(".cl-aside").filter(has_text=NOTICE_MARK).last
        try:
            await popup.wait_for(state="attached", timeout=timeout if i == 0 else 800)
        except Exception:
            break

        box = popup.locator(f'[role="checkbox"][aria-label="{NOTICE_SKIP_LABEL}"]')
        try:
            if await box.count() > 0:
                if await box.first.get_attribute("aria-checked") != "true":
                    await box.first.click(timeout=3000)
                    await page.wait_for_timeout(300)
        except Exception:
            pass

        for loc in (
            popup.locator('[role="button"]:visible').filter(has_text=re.compile(r"^닫기$")),
            popup.locator(".cl-dialog-close:visible"),
        ):
            try:
                if await loc.count() == 0:
                    continue
                await loc.last.click(timeout=3000)
                await page.wait_for_timeout(500)
                if await page.locator(_NOTICE_STILL_OPEN).count() == 0:
                    closed_any = True
                    break
            except Exception:
                continue
        else:
            break

        if await page.locator(_NOTICE_STILL_OPEN).count() == 0:
            break
    return closed_any


JS_PASS_OVERLAY = """
(s) => { let n = 0; document.querySelectorAll(s).forEach(e => {
  const st = getComputedStyle(e);
  if (st.display !== 'none' && st.visibility !== 'hidden' && st.pointerEvents !== 'none') {
    e.style.setProperty('pointer-events', 'none', 'important'); n++; } }); return n; }
"""

SUBMIT_POPUP_STEPS = (
    ("알림", "알림 최종 결재자 이외의 결재자는 검토로 변경합니다 확인"),
    ("확인", "확인 상신하겠습니까? 확인 취소"),
)


def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip()


async def safe_click(page: Page, locator, timeout: int = 5000):
    await wait_overlay(page)
    await locator.scroll_into_view_if_needed()
    try:
        await locator.click(timeout=timeout)
    except Exception as e:
        if "intercepts pointer events" not in str(e):
            raise
        # EVPN·느린 회선에서 로딩 가림막이 오래 걸릴 때 최대 60초 대기 후 끝내 안 걷히면 클릭만 통과
        await wait_overlay(page, timeout=60000)
        try:
            await locator.click(timeout=max(timeout, 10000))
        except Exception as e2:
            if "intercepts pointer events" not in str(e2):
                raise
            await page.evaluate(JS_PASS_OVERLAY, LOAD_OVERLAY)
            await locator.click(timeout=max(timeout, 15000))
    await wait_overlay(page)


async def select_child(page: Page, modal, child_name: str | None = None, log_cb=None):
    """육아시간 '자녀명' 콤보 선택 (미지정 시 자녀가 1명이면 자동 선택)"""
    combo = modal.locator('[role="combobox"][aria-label^="자녀명"]').first
    await combo.wait_for(state="visible", timeout=10000)
    await combo.scroll_into_view_if_needed()
    await combo.click(force=True)
    popup = page.locator('.cl-combobox-list[role="listbox"]').last
    await popup.wait_for(state="visible", timeout=5000)
    names = [t.strip() for t in await popup.locator('.cl-combobox-item[role="option"]').all_inner_texts()]
    names = [t for t in names if t and t != "선택"]
    await page.keyboard.press("Tab")
    await page.wait_for_timeout(400)

    if not names:
        raise RuntimeError(
            "육아시간 '자녀명' 목록이 비어 있습니다. 나이스 인사기록에 자녀 등록 여부를 교무/인사 담당자에게 확인해 주세요."
        )
    if child_name:
        hit = [n for n in names if n == child_name] or [n for n in names if child_name in n]
        if not hit:
            raise RuntimeError(f"자녀명 '{child_name}'이(가) 나이스 목록에 없습니다. (목록: {', '.join(names)})")
        pick = hit[0]
    elif len(names) == 1:
        pick = names[0]
    else:
        raise RuntimeError(f"나이스에 등록된 자녀가 여러 명입니다. '자녀명' 칸에 대상 자녀 이름을 입력해 주세요. (목록: {', '.join(names)})")

    await select_combo(page, combo, pick)
    if log_cb:
        log_cb(f"👶 육아시간 대상 자녀 선택: {pick}")


async def fill_text(page: Page, locator, text: str):
    await safe_click(page, locator)
    await locator.press("Control+a")
    await locator.press("Backspace")
    await locator.type(text, delay=20)
    await page.wait_for_timeout(100)


async def select_combo(page: Page, combo_loc, option_text: str):
    await wait_overlay(page)
    await combo_loc.scroll_into_view_if_needed()
    await page.wait_for_timeout(200)
    await combo_loc.click(force=True)
    await page.wait_for_timeout(300)

    popup = page.locator('.cl-combobox-list[role="listbox"]').last
    await popup.wait_for(state="visible", timeout=5000)
    await popup.hover()

    for _ in range(6):
        await page.mouse.wheel(0, -400)
        await page.wait_for_timeout(60)

    opt = popup.locator('.cl-combobox-item[role="option"]').get_by_text(option_text, exact=True)
    for _ in range(16):
        if await opt.count() > 0 and await opt.first.is_visible():
            break
        await page.mouse.wheel(0, 150)
        await page.wait_for_timeout(100)

    if await opt.count() > 0 and await opt.first.is_visible():
        await opt.first.click(force=True)
    else:
        sub_opt = popup.locator(f".cl-combobox-item[role='option']:has-text('{option_text}')")
        if await sub_opt.count() > 0 and await sub_opt.first.is_visible():
            await sub_opt.first.click(force=True)
        else:
            raise RuntimeError(f"콤보박스 옵션 '{option_text}'을(를) 찾을 수 없습니다.")
    await page.wait_for_timeout(200)
    await wait_overlay(page)


async def handle_submit_approval(page: Page, modal_dialog, approval_line_name: str, log_cb=None, progress_cb=None):
    """승인요청 -> 기안문서상신 -> 개인결재선 지정 -> 상신 -> 확인 팝업 순서 처리"""
    def cb(msg):
        if log_cb:
            log_cb(msg)
    def prog(pct, step_idx, label):
        if progress_cb:
            progress_cb(pct, step_idx, label)

    prog(76, 3, "승인요청 전송 중...")
    cb("1. [승인요청] 클릭 중...")
    submit_btn = modal_dialog.locator(
        "button:has-text('승인요청'), [role='button']:has-text('승인요청'), .cl-button:has-text('승인요청'), .cl-text-wrapper:has-text('승인요청')"
    ).first
    if await submit_btn.count() == 0:
        submit_btn = modal_dialog.get_by_text("승인요청", exact=True).first
    await safe_click(page, submit_btn)
    await page.wait_for_timeout(1500)

    alerts = await page.locator("[role='dialog'][aria-label='알림']").all()
    for a in alerts:
        if await a.is_visible():
            ok_b = a.locator("button:has-text('확인'), .cl-button:has-text('확인')").first
            if await ok_b.count() > 0:
                await ok_b.click()
                await page.wait_for_timeout(500)

    prog(82, 3, "기안문서상신 창 열기...")
    cb("2. [기안문서상신] 창 대기 중...")
    doc_dialog = page.locator("[role='dialog'][aria-label='기안문서상신']")
    await doc_dialog.wait_for(state="visible", timeout=15000)

    prog(86, 3, f"결재선 '{approval_line_name}' 지정 중...")
    cb("3. [개인결재선] 선택 중...")
    personal_line_btn = doc_dialog.locator(".cl-text-wrapper:has-text('개인결재선'), [role='button']:has-text('개인결재선')").first
    await safe_click(page, personal_line_btn)
    await page.wait_for_timeout(1000)

    if not (approval_line_name or "").strip():
        raise RuntimeError("적용할 결재선 이름이 비어 있습니다. [⚙️ 설정] 탭에서 결재선 이름을 입력해 주세요.")

    cb(f"4. 결재선 프리셋 '{approval_line_name}' 적용 중...")
    line_dialog = page.locator("[role='dialog'][aria-label*='결재선 지정']")
    await line_dialog.wait_for(state="visible", timeout=10000)

    preset_row = line_dialog.get_by_text(approval_line_name, exact=True).first
    if await preset_row.count() == 0:
        preset_row = line_dialog.locator(f".cl-text:has-text('{approval_line_name}')").first
    if await preset_row.count() == 0:
        raise RuntimeError(
            f"결재선 '{approval_line_name}'을(를) 나이스 개인결재선 목록에서 찾을 수 없습니다.\n"
            f"나이스에 해당 이름의 개인결재선이 등록되어 있는지, [⚙️ 설정] 탭의 결재선 이름과 일치하는지 확인해 주세요."
        )
    await safe_click(page, preset_row)
    await page.wait_for_timeout(800)

    assign_btn = line_dialog.locator("[role='button']:has-text('지정'), .cl-button:has-text('지정')").first
    await safe_click(page, assign_btn)
    await page.wait_for_timeout(1000)

    prog(92, 4, "최종 결재 상신 중...")
    cb("5. [상신] 버튼 클릭 중...")
    real_submit_btn = doc_dialog.locator("[role='button'][aria-label='상신'], .cl-button:has-text('상신')").first
    await safe_click(page, real_submit_btn)
    await page.wait_for_timeout(1000)

    prog(96, 4, "상신 확인 팝업 검증 및 처리 중...")
    cb("6. 확인 및 최종 팝업 검증 중...")
    submitted = False
    step_ptr = 0
    for _ in range(6):
        await page.wait_for_timeout(800)
        popups = await page.locator("[role='dialog'].modal-msg").all()
        visible_popups = [md for md in popups if await md.is_visible()]
        if not visible_popups:
            if submitted:
                break
            continue

        if len(visible_popups) > 1:
            raise RuntimeError(f"예상치 못한 확인창이 {len(visible_popups)}개 겹쳐 떠 있어 안전을 위해 상신을 중단했습니다.")

        md = visible_popups[0]
        aria = (await md.get_attribute("aria-label")) or ""
        raw_txt = (await md.inner_text()) or ""
        norm = norm_text(raw_txt)

        if "마지막 결재자의 결재구분은 결재로 지정하세요" in norm:
            raise RuntimeError("결재선 설정 오류: 나이스 개인결재선에서 마지막 결재자를 '검토'가 아닌 '결재'로 수정해야 합니다.")

        ok_btn = md.locator('[role="button"]').filter(has_text=re.compile(r"^\s*확인\s*$"))
        if await ok_btn.count() == 0:
            ok_btn = md.locator("button:has-text('확인'), .cl-button:has-text('확인')").first

        # 최종 완료 알림 ('상신을 완료하였습니다')
        if submitted and "상신을 완료하였습니다" in norm:
            await ok_btn.first.click()
            await page.wait_for_timeout(600)
            break

        # 기대된 정확 문구만 순서대로 통과 (중복 신청 등 경고창 오승인 원천 차단)
        matched_step = None
        for idx, (exp_aria, exp_text) in enumerate(SUBMIT_POPUP_STEPS):
            if aria == exp_aria and norm == exp_text:
                matched_step = idx
                break

        if matched_step is None:
            raise RuntimeError(f"예상과 다른 경고/확인창이 떠서 안전을 위해 상신을 중단했습니다.\n내용: [{aria}] {norm}")
        if matched_step < step_ptr:
            raise RuntimeError(f"이미 지난 단계의 확인창이 다시 떠서 중단했습니다.\n내용: [{aria}] {norm}")

        await ok_btn.first.click()
        step_ptr = matched_step + 1
        if matched_step == len(SUBMIT_POPUP_STEPS) - 1:
            submitted = True
        await page.wait_for_timeout(800)

    if not submitted:
        raise RuntimeError("'상신하겠습니까?' 확인창을 완료하지 못했습니다. 나이스에서 상신 상태를 직접 확인해 주세요.")

    prog(100, 5, "결재 상신 완료!")
    cb("🎉 상신 완료!")
    return True


async def add_trip_companions(page: Page, modal, companions: list[str], log_cb=None):
    """출장신청 모달의 '출장자 찾기(새 창 열림)' 팝업에서 동반 출장자를 검색·추가하고 동일시간을 설정합니다."""
    def cb(msg):
        if log_cb:
            log_cb(msg)

    add_open_btn = modal.locator("[role='button'][aria-label='출장자 찾기(새 창 열림)']").first
    popup = page.locator("[role='dialog'][aria-label='출장자 선택']")

    for raw_name in companions:
        name = raw_name.strip()
        if not name:
            continue

        # 팝업이 닫혀 있으면 열기
        if not await popup.is_visible():
            await safe_click(page, add_open_btn)
            await popup.wait_for(state="visible", timeout=8000)
            await page.wait_for_timeout(400)
            await wait_overlay(page)

        # 성명 입력 후 조회
        name_inp = popup.locator("input[aria-label='성명']").first
        await fill_text(page, name_inp, name)
        search_btn = popup.locator("[role='button']:has-text('조회')").first
        await safe_click(page, search_btn)
        await page.wait_for_timeout(800)
        await wait_overlay(page)

        # 그리드에서 성명 정확 일치 행(재직 우선) 찾아 체크박스 좌표 획득
        target_box = await popup.evaluate("""(el, targetName) => {
            const rows = Array.from(el.querySelectorAll('.cl-grid-row, [role="row"]')).filter(r => {
                const rect = r.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0 && r.querySelector('[role="checkbox"]');
            });
            const matches = [];
            for (const row of rows) {
                const cells = Array.from(row.querySelectorAll('.cl-grid-cell, [role="gridcell"], [role="cell"]'))
                    .map(c => (c.innerText || '').trim());
                const text = (row.innerText || '').trim();
                // 헤더 행 제외
                if (text.includes('부서') && text.includes('성명')) continue;
                const exactCell = cells.some(c => c === targetName);
                if (!exactCell && !text.includes(targetName)) continue;
                const isActive = cells.includes('재직') || text.includes('재직');
                const cbEl = row.querySelector('[role="checkbox"]');
                const rect = cbEl.getBoundingClientRect();
                matches.push({
                    exact: exactCell,
                    active: isActive,
                    checked: cbEl.getAttribute('aria-checked') === 'true',
                    x: rect.x + rect.width / 2,
                    y: rect.y + rect.height / 2,
                    summary: cells.filter(Boolean).join(' / ')
                });
            }
            if (!matches.length) return null;
            matches.sort((a, b) => (Number(b.exact) - Number(a.exact)) || (Number(b.active) - Number(a.active)));
            return matches[0];
        }""", name)

        if not target_box:
            raise RuntimeError(f"동반 출장자 '{name}'을(를) 나이스 출장자 목록에서 찾을 수 없습니다. 성명을 확인해 주세요.")

        if not target_box["checked"]:
            await page.mouse.click(target_box["x"], target_box["y"])
            await page.wait_for_timeout(300)

        # [추가] 버튼 클릭
        confirm_add_btn = popup.locator("[role='button'][aria-label='추가']").first
        await safe_click(page, confirm_add_btn)
        await page.wait_for_timeout(600)
        await wait_overlay(page)

        # 알림/중복 안내 팝업이 떴다면 확인 클릭
        alert_ok = page.locator("[role='dialog']:not([aria-label='출장신청']):not([aria-label='출장자 선택']) [role='button']:has-text('확인')").first
        try:
            if await alert_ok.is_visible():
                await safe_click(page, alert_ok)
                await page.wait_for_timeout(300)
        except Exception:
            pass

        cb(f"   ✓ 동반 출장자 추가: {name} ({target_box.get('summary', '')})")

    # 팝업이 열려 있으면 닫기
    try:
        if await popup.is_visible():
            close_btn = popup.locator("[role='button']:has-text('닫기')").first
            await safe_click(page, close_btn)
            await page.wait_for_timeout(400)
    except Exception:
        pass

    # 동일시간설정 클릭하여 모든 출장자 시간 일괄 동기화
    try:
        sync_btn = modal.locator("[role='button']:has-text('동일시간설정')").first
        if await sync_btn.is_visible():
            await safe_click(page, sync_btn)
            await page.wait_for_timeout(500)
            # 확인 팝업 대응
            alert_ok = page.locator("[role='dialog']:not([aria-label='출장신청']) [role='button']:has-text('확인')").first
            if await alert_ok.is_visible():
                await safe_click(page, alert_ok)
                await page.wait_for_timeout(300)
            cb("   ✓ 전체 출장자 동일시간설정 적용 완료")
    except Exception as e:
        cb(f"   ⚠️ 동일시간설정 클릭 생략 ({str(e)[:40]})")

    # 출장자 목록이 증빙 캡처에 보이도록 모달 하단으로 스크롤
    try:
        await modal.evaluate("""(el) => {
            const scrollers = [el, ...el.querySelectorAll('*')].filter(n => n.scrollHeight > n.clientHeight + 20);
            for (const s of scrollers) {
                if (s.clientHeight > 300) s.scrollTop = s.scrollHeight;
            }
        }""")
        await page.wait_for_timeout(300)
    except Exception:
        pass


async def launch_chromium_context(p, log_cb=None):
    """Chrome · Edge · 네이버 웨일 · Brave · Vivaldi 등 설치된 Chromium 기반 브라우저를 자동 탐지해 실행합니다."""
    def cb(msg):
        if log_cb:
            log_cb(msg)

    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    prog_files = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    prog_files_x86 = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))

    candidates = [
        ("Chrome", "chrome", {"channel": "chrome"}),
        ("Microsoft Edge", "msedge", {"channel": "msedge"}),
    ]

    extra_browsers = [
        ("네이버 웨일", "whale", [
            prog_files / "Naver" / "Naver Whale" / "Application" / "whale.exe",
            prog_files_x86 / "Naver" / "Naver Whale" / "Application" / "whale.exe",
            local_app / "Naver" / "Naver Whale" / "Application" / "whale.exe",
        ]),
        ("Brave", "brave", [
            prog_files / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            prog_files_x86 / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            local_app / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
        ]),
        ("Vivaldi", "vivaldi", [
            local_app / "Vivaldi" / "Application" / "vivaldi.exe",
            prog_files / "Vivaldi" / "Application" / "vivaldi.exe",
        ]),
        ("Opera", "opera", [
            local_app / "Programs" / "Opera" / "opera.exe",
            prog_files / "Opera" / "opera.exe",
        ]),
    ]
    for label, tag, paths in extra_browsers:
        for exe in paths:
            if exe.is_file():
                candidates.append((label, tag, {"executable_path": str(exe)}))
                break

    candidates.append(("Chromium", "chromium", {}))

    common_kwargs = dict(
        headless=True,
        slow_mo=30,
        args=[
            "--profile-directory=Default",
            "--disable-blink-features=AutomationControlled",
            "--disable-features=PrivateNetworkAccessForNavigations,PrivateNetworkAccessPermissionPrompt,PermissionChip",
            "--disable-web-security",
            "--allow-running-insecure-content",
            "--test-type",
            "--noerrdialogs",
            "--window-size=1440,900",
        ],
        ignore_default_args=["--enable-automation", "--no-sandbox"],
        viewport={"width": 1440, "height": 900},
    )

    last_err = None
    for label, tag, opts in candidates:
        prof_dir = PROFILE_DIR if tag == "chrome" else (PROFILE_DIR.parent / f"profile_{tag}")
        prof_dir.mkdir(parents=True, exist_ok=True)
        try:
            ctx = await p.chromium.launch_persistent_context(
                user_data_dir=prof_dir,
                **opts,
                **common_kwargs,
            )
            cb(f"🌐 브라우저 엔진: {label}")
            return ctx
        except Exception as e:
            last_err = e
            continue

    raise RuntimeError(
        "사용 가능한 Chromium 기반 브라우저(Chrome, Microsoft Edge, 네이버 웨일 등)를 찾을 수 없습니다.\n"
        f"브라우저 설치 상태를 확인해 주세요. (원인: {str(last_err)[:120]})"
    )


async def set_trip_checkbox(page, modal, label_text: str, checked: bool, alt_labels=None, log_cb=None):
    """출장신청 모달의 체크박스('여비지급하지않음', '공용차량 이용여부' 등)를 원하는 상태(checked)로 설정"""
    def cb(msg):
        if log_cb:
            log_cb(msg)

    labels_to_try = [label_text] + list(alt_labels or [])
    sel = ", ".join(f'[role="checkbox"][aria-label*="{lb}"]' for lb in labels_to_try)
    direct = modal.locator(sel)
    try:
        if await direct.count() > 0:
            box_el = direct.first
            cur = (await box_el.get_attribute("aria-checked")) == "true"
            if cur != checked:
                await safe_click(page, box_el)
                await page.wait_for_timeout(300)
            return
    except Exception:
        pass

    info = await modal.evaluate("""(targetLabels) => {
        const isVis = (el) => {
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        };
        const labels = Array.from(document.querySelectorAll('.cl-text, .cl-output, label, span, div'))
            .filter(el => {
                if (!isVis(el)) return false;
                const txt = (el.innerText || '').trim();
                return targetLabels.some(lb => txt === lb);
            });
        if (!labels.length) return null;
        const lr = labels[0].getBoundingClientRect();
        const ly = lr.y + lr.height / 2;

        const cbs = Array.from(document.querySelectorAll('[role="checkbox"], .cl-checkbox, input[type="checkbox"]'))
            .filter(el => {
                if (!isVis(el)) return false;
                const r = el.getBoundingClientRect();
                const cy = r.y + r.height / 2;
                return Math.abs(cy - ly) < 28 && r.x >= lr.right - 10 && r.x <= lr.right + 220;
            })
            .sort((a, b) => a.getBoundingClientRect().x - b.getBoundingClientRect().x);

        if (!cbs.length) return null;
        const target = cbs[0];
        const tr = target.getBoundingClientRect();
        const isChecked = (
            target.getAttribute('aria-checked') === 'true' ||
            target.classList.contains('cl-checked') ||
            !!target.checked ||
            !!target.querySelector('.cl-checked, [aria-checked="true"], input:checked')
        );
        return { x: tr.x + tr.width / 2, y: tr.y + tr.height / 2, checked: isChecked };
    }""", labels_to_try)

    if info:
        if bool(info["checked"]) != checked:
            await page.mouse.click(info["x"], info["y"])
            await page.wait_for_timeout(300)
        return

    if checked:
        raise RuntimeError(f"출장신청 화면에서 '{label_text}' 체크박스를 찾을 수 없습니다.")
    cb(f"ℹ️ '{label_text}' 체크박스를 찾지 못해 기본값(미체크)으로 진행합니다.")


async def run_submission(task_type: str, params: dict, log_cb=None, progress_cb=None):
    """
    task_type: '복무' or '출장'
    """
    def cb(msg):
        if log_cb:
            log_cb(msg)
    def prog(pct, step_idx, label):
        if progress_cb:
            progress_cb(pct, step_idx, label)

    cfg = load_config_safe()
    neis_url = cfg.get("neis_url") or DEFAULT_CONFIG["neis_url"]
    contact = cfg.get("contact", "")
    dry_run = params.get("dry_run", False)
    approval_line = params.get("approval_line") or cfg.get("approval_line", "조퇴")

    cert_name = cfg.get("cert_name", "")
    cert_pw = keyring.get_password(KEYRING_SERVICE, cert_name) if cert_name else None

    prog(8, 0, "백그라운드 브라우저 준비 중...")
    cb(f"🚀 나이스 백그라운드 연결 중... (모드: {'연습' if dry_run else '실제 상신'})")

    async with async_playwright() as p:
        context = await launch_chromium_context(p, log_cb=cb)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")

        try:
            prog(18, 0, "나이스 접속 및 인증서 로그인 중...")
            cb(f"🔐 나이스 접속 중... ({neis_url})")
            await page.goto(neis_url)
            prog(26, 0, "인증서 자동 로그인 처리 중...")
            await auto_login(page, cert_name, cert_pw, log_cb=cb)
            await page.wait_for_selector("text=로그아웃", timeout=120_000)
            await page.wait_for_timeout(1000)
            await dismiss_notice_popup(page, timeout=2000)
            prog(38, 1, "로그인 완료 · 업무 메뉴 이동 중...")
            cb("✅ 로그인 성공!")

            screenshot_path = SCREENSHOT_DIR / f"{task_type}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"

            if task_type == "복무":
                cb("📋 [개인근무상황관리] 메뉴 진입 중...")
                await page.evaluate("() => document.querySelector('a[data-itemid][title=\"개인근무상황관리\"]').click()")
                await page.wait_for_timeout(2000)
                await wait_overlay(page)

                prog(48, 2, "근무상황신청 창 여는 중...")
                cb("📝 [신청] 버튼 클릭 및 폼 작성 중...")
                apply_cand = page.locator(".cl-text-wrapper:has-text('신청')").all()
                for c in await apply_cand:
                    if await c.is_visible() and (await c.text_content()).strip() == "신청":
                        await safe_click(page, c)
                        break
                await page.wait_for_timeout(1500)

                modal = page.locator("[role='dialog'][aria-label='근무상황신청']")
                await modal.wait_for(state="visible", timeout=10000)

                prog(56, 2, "복무 구분 및 날짜 입력 중...")
                kind = params["kind"]
                if kind == "공가":
                    parent_type = "공가"
                elif kind.startswith("병"):
                    parent_type = "병가"
                else:
                    parent_type = "연가"

                if parent_type != "연가":
                    combo_parent = modal.locator('div[role="combobox"][aria-label*="근무상황대분류"]').first
                    await select_combo(page, combo_parent, parent_type)
                    await page.wait_for_timeout(1000)

                combo_sub = modal.locator('div[role="combobox"][aria-label*="근무상황소분류"]').first
                try:
                    sub_disabled = await combo_sub.get_attribute("aria-disabled")
                    if sub_disabled != "true":
                        await select_combo(page, combo_sub, kind)
                except Exception:
                    if kind not in ("연가", "병가", "공가"):
                        raise

                start_date_val = params.get("start_date") or params["date"]
                end_date_val = params.get("end_date") or start_date_val
                start_date_inp = modal.locator('input[aria-label="신청기간 시작일자"]').first
                end_date_inp = modal.locator('input[aria-label="신청기간 종료일자"]').first
                await fill_text(page, start_date_inp, start_date_val)
                await fill_text(page, end_date_inp, end_date_val)

                prog(64, 2, "신청 시간 및 사유 입력 중...")
                if kind not in ("연가", "병가"):
                    start_hm = round_to_step(params["start_hm"])
                    end_hm = round_to_step(params["end_hm"])
                    sh, sm = start_hm.split(":")
                    eh, em = end_hm.split(":")

                    start_h_combo = modal.locator('[role="combobox"][aria-label^="시작 시"], [role="combobox"][aria-label*="시작시간"]').first
                    start_m_combo = modal.locator('[role="combobox"][aria-label^="시작 분"], [role="combobox"][aria-label*="시작분"]').first
                    end_h_combo = modal.locator('[role="combobox"][aria-label^="종료 시"], [role="combobox"][aria-label*="종료시간"]').first
                    end_m_combo = modal.locator('[role="combobox"][aria-label^="종료 분"], [role="combobox"][aria-label*="종료분"]').first

                    try:
                        if await start_h_combo.count() > 0 and (await start_h_combo.get_attribute("aria-disabled")) != "true":
                            await select_combo(page, start_h_combo, sh)
                            await select_combo(page, start_m_combo, sm)
                            await select_combo(page, end_h_combo, eh)
                            await select_combo(page, end_m_combo, em)
                    except Exception:
                        if kind != "공가":
                            raise

                # 연가: 나이스 필수 '연가사유' 콤보박스를 연락처·사유보다 먼저 선택 (드롭다운 변경 시 연락처·사유가 초기화됨)
                if kind == "연가":
                    leave_reason_cb = modal.locator('[role="combobox"][aria-label*="연가사유"]').first
                    if await leave_reason_cb.count() > 0 and await leave_reason_cb.is_visible():
                        dis = await leave_reason_cb.get_attribute("aria-disabled")
                        if dis != "true":
                            cur_txt = (await leave_reason_cb.inner_text()).strip()
                            if cur_txt in ("", "선택"):
                                target_opt = params.get("leave_reason_code") or "휴업일"
                                cb(f"🏷️ 연가사유 선택 중: {target_opt}")
                                await select_combo(page, leave_reason_cb, target_opt)
                                await page.wait_for_timeout(300)

                if contact:
                    await fill_text(page, modal.locator('input[aria-label="연락처"]').first, contact)
                await fill_text(page, modal.locator('input[aria-label="사유 또는 용무"]').first, params["reason"])

                # 육아시간: 대상 자녀 선택 및 만8세 초과·초2 이하 체크
                if params["kind"] == "육아시간":
                    await select_child(page, modal, params.get("child", "").strip() or None, log_cb=cb)
                    if params.get("over8"):
                        over8_box = modal.locator('[role="checkbox"][aria-label="만8세초과,초등학교2학년이하"]').first
                        if await over8_box.count() > 0 and (await over8_box.get_attribute("aria-checked")) != "true":
                            await safe_click(page, over8_box)

                await page.screenshot(path=str(screenshot_path))
                prog(72, 2, "폼 작성 완료 · 증빙 저장됨")
                cb(f"📸 폼 입력 완료! 증빙 저장: {screenshot_path.name}")

                if dry_run:
                    prog(100, 5, "연습 모드 검증 완료!")
                    cb("🧪 [연습 모드] 폼 작성 검증 완료. 상신하지 않고 종료합니다.")
                else:
                    await handle_submit_approval(page, modal, approval_line, log_cb=cb, progress_cb=progress_cb)

            elif task_type == "특별휴가":
                cb("🎁 [개인근무상황관리] 특별휴가 진입 중...")
                await page.evaluate("() => document.querySelector('a[data-itemid][title=\"개인근무상황관리\"]').click()")
                await page.wait_for_timeout(2000)
                await wait_overlay(page)

                prog(48, 2, "근무상황신청(특별휴가) 창 여는 중...")
                cb("📝 [신청] 버튼 클릭 및 폼 작성 중...")
                apply_cand = page.locator(".cl-text-wrapper:has-text('신청')").all()
                for c in await apply_cand:
                    if await c.is_visible() and (await c.text_content()).strip() == "신청":
                        await safe_click(page, c)
                        break
                await page.wait_for_timeout(1500)

                modal = page.locator("[role='dialog'][aria-label='근무상황신청']")
                await modal.wait_for(state="visible", timeout=10000)

                prog(56, 2, "특별휴가 구분 및 기간 입력 중...")
                combo_parent = modal.locator('div[role="combobox"][aria-label*="근무상황대분류"]').first
                await select_combo(page, combo_parent, "특별휴가")
                await page.wait_for_timeout(1200)

                combo_sub = modal.locator('div[role="combobox"][aria-label*="근무상황소분류"]').first
                await select_combo(page, combo_sub, params["kind"])
                await page.wait_for_timeout(600)

                # 특별휴가(가족돌봄휴가 등) 선택 직후 뜨는 안내 '알림' 팝업 자동 닫기
                for _ in range(3):
                    closed_alert = False
                    for al in await page.locator("[role='dialog'][aria-label='알림'], .modal-msg").all():
                        if await al.is_visible():
                            ok_b = al.locator("button:has-text('확인'), .cl-button:has-text('확인'), [role='button']:has-text('확인')").first
                            if await ok_b.count() > 0 and await ok_b.is_visible():
                                await ok_b.click(force=True)
                                await page.wait_for_timeout(500)
                                closed_alert = True
                                break
                    if not closed_alert:
                        break

                start_date = params.get("start_date") or params["date"]
                end_date = params.get("end_date") or start_date
                await fill_text(page, modal.locator('input[aria-label="신청기간 시작일자"]').first, start_date)
                await fill_text(page, modal.locator('input[aria-label="신청기간 종료일자"]').first, end_date)

                prog(64, 2, "신청 시간·연락처·사유 입력 중...")
                start_hm = round_to_step(params["start_hm"])
                end_hm = round_to_step(params["end_hm"])
                sh, sm = start_hm.split(":")
                eh, em = end_hm.split(":")

                await select_combo(page, modal.locator('[role="combobox"][aria-label^="시작 시"], [role="combobox"][aria-label*="시작시간"]').first, sh)
                await select_combo(page, modal.locator('[role="combobox"][aria-label^="시작 분"], [role="combobox"][aria-label*="시작분"]').first, sm)
                await select_combo(page, modal.locator('[role="combobox"][aria-label^="종료 시"], [role="combobox"][aria-label*="종료시간"]').first, eh)
                await select_combo(page, modal.locator('[role="combobox"][aria-label^="종료 분"], [role="combobox"][aria-label*="종료분"]').first, em)

                if contact:
                    await fill_text(page, modal.locator('input[aria-label="연락처"]').first, contact)
                await fill_text(page, modal.locator('input[aria-label="사유 또는 용무"]').first, params["reason"])

                # 육아시간: 대상 자녀 선택 및 만8세 초과·초2 이하 체크
                if params["kind"] == "육아시간":
                    await select_child(page, modal, params.get("child", "").strip() or None, log_cb=cb)
                    if params.get("over8"):
                        over8_box = modal.locator('[role="checkbox"][aria-label="만8세초과,초등학교2학년이하"]').first
                        if await over8_box.count() > 0 and (await over8_box.get_attribute("aria-checked")) != "true":
                            await safe_click(page, over8_box)

                await page.screenshot(path=str(screenshot_path))
                prog(72, 2, "폼 작성 완료 · 증빙 저장됨")
                cb(f"📸 폼 입력 완료! 증빙 저장: {screenshot_path.name}")

                if dry_run:
                    prog(100, 5, "연습 모드 검증 완료!")
                    cb("🧪 [연습 모드] 폼 작성 검증 완료. 상신하지 않고 종료합니다.")
                else:
                    await handle_submit_approval(page, modal, approval_line, log_cb=cb, progress_cb=progress_cb)

            elif task_type == "초과근무":
                cb("⏰ [개인초과근무관리] 메뉴 진입 중...")
                await page.evaluate("() => document.querySelector('a[data-itemid][title=\"개인초과근무관리\"]').click()")
                await page.wait_for_timeout(2000)
                await wait_overlay(page)

                prog(48, 2, "초과근무신청 창 여는 중...")
                cb("📝 [신청] 버튼 클릭 및 모달 대기 중...")
                apply_cand = page.locator(".cl-text-wrapper:has-text('신청')").all()
                for c in await apply_cand:
                    if await c.is_visible() and (await c.text_content()).strip() == "신청":
                        box = await c.bounding_box()
                        await page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                        break
                await page.wait_for_timeout(2000)

                modal = page.locator("[role='dialog'][aria-label='초과근무신청']")
                await modal.wait_for(state="visible", timeout=10000)

                prog(56, 2, "초과근무 일자 및 시간 입력 중...")
                await fill_text(page, modal.locator('input[aria-label="초과근무일자"]').first, params["date"])

                ot_kind = params.get("kind", "시간외 근무")
                if ot_kind and ot_kind != "시간외 근무":
                    await select_combo(page, modal.locator('div[role="combobox"][aria-label*="초과근무종별"]').first, ot_kind)

                sh, sm = params["start_hm"].split(":")
                eh, em = params["end_hm"].split(":")
                await fill_text(page, modal.locator('input[aria-label="신청시작시"]').first, sh)
                await fill_text(page, modal.locator('input[aria-label="신청시작분"]').first, sm)
                await fill_text(page, modal.locator('input[aria-label="신청종료시"]').first, eh)
                end_m_inp = modal.locator('input[aria-label="신청종료분"]').first
                await fill_text(page, end_m_inp, em)
                await end_m_inp.press("Tab")
                await page.wait_for_timeout(400)

                prog(64, 2, "하여야 할 일 입력 중...")
                await fill_text(page, modal.locator('textarea[aria-label="하여야 할 일"]').first, params["reason"])

                await page.screenshot(path=str(screenshot_path))
                prog(72, 2, "폼 작성 완료 · 증빙 저장됨")
                cb(f"📸 폼 입력 완료! 증빙 저장: {screenshot_path.name}")

                if dry_run:
                    prog(100, 5, "연습 모드 검증 완료!")
                    cb("🧪 [연습 모드] 폼 작성 검증 완료. 상신하지 않고 종료합니다.")
                else:
                    await handle_submit_approval(page, modal, approval_line, log_cb=cb, progress_cb=progress_cb)

            elif task_type == "41조연수":
                cb("📚 [개인근무상황관리] 41조연수 진입 중...")
                await page.evaluate("() => document.querySelector('a[data-itemid][title=\"개인근무상황관리\"]').click()")
                await page.wait_for_timeout(2000)
                await wait_overlay(page)

                prog(48, 2, "근무상황신청(41조연수) 창 여는 중...")
                cb("📝 [신청] 버튼 클릭 및 폼 작성 중...")
                apply_cand = page.locator(".cl-text-wrapper:has-text('신청')").all()
                for c in await apply_cand:
                    if await c.is_visible() and (await c.text_content()).strip() == "신청":
                        await safe_click(page, c)
                        break
                await page.wait_for_timeout(1500)

                modal = page.locator("[role='dialog'][aria-label='근무상황신청']")
                await modal.wait_for(state="visible", timeout=10000)

                prog(56, 2, "41조연수 분류 및 기간 입력 중...")
                combo_parent = modal.locator('div[role="combobox"][aria-label*="근무상황대분류"]').first
                await select_combo(page, combo_parent, "연수")
                await page.wait_for_timeout(1200)

                start_date = params.get("start_date") or params["date"]
                end_date = params.get("end_date") or start_date
                await fill_text(page, modal.locator('input[aria-label="신청기간 시작일자"]').first, start_date)
                await fill_text(page, modal.locator('input[aria-label="신청기간 종료일자"]').first, end_date)
                await page.wait_for_timeout(300)

                prog(64, 2, "연락처·목적지·사유 입력 중...")
                if contact:
                    await fill_text(page, modal.locator('input[aria-label="연락처"]').first, contact)
                await fill_text(page, modal.locator('input[aria-label="사유 또는 용무"]').first, params["reason"])
                place_val = params.get("place", "").strip()
                if place_val:
                    await fill_text(page, modal.locator('input[aria-label="목적지"]').first, place_val)

                await page.screenshot(path=str(screenshot_path))
                prog(72, 2, "폼 작성 완료 · 증빙 저장됨")
                cb(f"📸 폼 입력 완료! 증빙 저장: {screenshot_path.name}")

                if dry_run:
                    prog(100, 5, "연습 모드 검증 완료!")
                    cb("🧪 [연습 모드] 폼 작성 검증 완료. 상신하지 않고 종료합니다.")
                else:
                    await handle_submit_approval(page, modal, approval_line, log_cb=cb, progress_cb=progress_cb)

            elif task_type == "출장":
                cb("🚗 [개인출장관리] 메뉴 진입 중...")
                await page.evaluate("() => document.querySelector('a[data-itemid][title=\"개인출장관리\"]').click()")
                await page.wait_for_timeout(2000)
                await wait_overlay(page)

                prog(48, 2, "출장신청 창 여는 중...")
                cb("📝 [신청] 버튼 클릭 및 모달 대기 중...")
                apply_cand = page.locator(".cl-text-wrapper:has-text('신청')").all()
                for c in await apply_cand:
                    if await c.is_visible() and (await c.text_content()).strip() == "신청":
                        box = await c.bounding_box()
                        await page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                        break
                await page.wait_for_timeout(2000)

                modal = page.locator("[role='dialog'][aria-label='출장신청']")
                await modal.wait_for(state="visible", timeout=10000)

                prog(56, 2, "출장 날짜 및 시간 입력 중...")
                cb("📅 출장 기간 및 시간 입력 중...")
                start_date = params.get("start_date") or params["date"]
                end_date = params.get("end_date") or start_date
                legacy_start = modal.locator("input[aria-label*='시작일자']")
                if await legacy_start.count() > 0:
                    await fill_text(page, legacy_start.first, start_date)
                    await fill_text(page, modal.locator("input[aria-label*='종료일자']").first, end_date)
                else:
                    # 나이스 신형 출장신청(기간정보 목록 그리드) 대응
                    vis_inputs = [inp for inp in await modal.locator("input").all() if await inp.is_visible()]
                    await fill_text(page, vis_inputs[0], start_date)
                    await fill_text(page, vis_inputs[1], end_date)

                start_hm = round_to_step(params["start_hm"])
                end_hm = round_to_step(params["end_hm"])
                sh, sm = start_hm.split(":")
                eh, em = end_hm.split(":")
                legacy_sh = modal.locator("[role='combobox'][aria-label^='시작 시'], [role='combobox'][aria-label*='시작시간']")
                if await legacy_sh.count() > 0:
                    await select_combo(page, legacy_sh.first, sh)
                    await select_combo(page, modal.locator("[role='combobox'][aria-label^='시작 분'], [role='combobox'][aria-label*='시작분']").first, sm)
                    await select_combo(page, modal.locator("[role='combobox'][aria-label^='종료 시'], [role='combobox'][aria-label*='종료시간']").first, eh)
                    await select_combo(page, modal.locator("[role='combobox'][aria-label^='종료 분'], [role='combobox'][aria-label*='종료분']").first, em)
                else:
                    vis_combos = [c for c in await modal.locator("[role='combobox']").all() if await c.is_visible()]
                    await select_combo(page, vis_combos[0], sh)
                    await select_combo(page, vis_combos[1], sm)
                    await select_combo(page, vis_combos[2], eh)
                    await select_combo(page, vis_combos[3], em)

                prog(64, 2, "출장종류·여비·출장지·목적 입력 중...")
                cb("🏷️ 출장종류 선택 중...")
                kind_combo = modal.locator("div[role='combobox'][aria-label*='출장종류']").first
                await select_combo(page, kind_combo, params["kind"])

                no_fee = bool(params.get("no_travel_fee", False))
                cb(f"💰 여비 구분 설정 중: {'여비부지급 (여비지급하지않음 체크)' if no_fee else '여비지급'}")
                await set_trip_checkbox(page, modal, "여비지급하지않음", no_fee, alt_labels=["여비부지급"], log_cb=cb)

                gov_car = bool(params.get("gov_car", False))
                if gov_car:
                    cb("🚐 공용차량 이용여부 체크 중...")
                await set_trip_checkbox(page, modal, "공용차량 이용여부", gov_car, alt_labels=["공용차량"], log_cb=cb)

                cb("⏱️ 출장 일수·시간 자동 보정...")
                try:
                    d_s = datetime.strptime(start_date, "%Y-%m-%d").date()
                    d_e = datetime.strptime(end_date, "%Y-%m-%d").date()
                    span_days = max(1, (d_e - d_s).days + 1)
                except Exception:
                    span_days = 1

                t_start = int(sh) * 60 + int(sm)
                t_end = int(eh) * 60 + int(em)
                diff = max(0, t_end - t_start)
                calc_h = diff // 60
                calc_m = diff % 60

                legacy_day = modal.locator("input[aria-label*='신청시간  일']")
                if await legacy_day.count() > 0:
                    day_inp = legacy_day.first
                    hour_inp = modal.locator("input[aria-label*='신청시간  시간']").first
                    min_inp = modal.locator("input[aria-label*='신청시간  분']").first
                else:
                    vis_inputs = [inp for inp in await modal.locator("input").all() if await inp.is_visible()]
                    day_inp = vis_inputs[2]
                    hour_inp = vis_inputs[3]
                    min_inp = vis_inputs[4]

                if span_days > 1:
                    await fill_text(page, day_inp, str(span_days))
                    await fill_text(page, hour_inp, "0")
                    await fill_text(page, min_inp, "0")
                elif diff >= 420:
                    await fill_text(page, day_inp, "1")
                    await fill_text(page, hour_inp, "0")
                    await fill_text(page, min_inp, "0")
                else:
                    await fill_text(page, day_inp, "0")
                    await fill_text(page, hour_inp, str(calc_h))
                    await fill_text(page, min_inp, str(calc_m))

                if contact:
                    await fill_text(page, modal.locator("input[aria-label='연락처']").first, contact)
                await fill_text(page, modal.locator("input[aria-label='출장지']").first, params.get("place", ""))
                await fill_text(page, modal.locator("input[aria-label='출장목적']").first, params["reason"])

                companions = params.get("companions") or []
                if isinstance(companions, str):
                    companions = [x.strip() for x in companions.replace(";", ",").split(",") if x.strip()]
                if companions:
                    prog(68, 2, f"동반 출장자 {len(companions)}명 추가 중...")
                    cb(f"👥 동반 출장자 추가 중: {', '.join(companions)}")
                    await add_trip_companions(page, modal, companions, log_cb=cb)

                await page.screenshot(path=str(screenshot_path))
                prog(72, 2, "폼 작성 완료 · 증빙 저장됨")
                cb(f"📸 폼 입력 완료! 증빙 저장: {screenshot_path.name}")

                if dry_run:
                    prog(100, 5, "연습 모드 검증 완료!")
                    cb("🧪 [연습 모드] 폼 작성 검증 완료. 상신하지 않고 종료합니다.")
                else:
                    await handle_submit_approval(page, modal, approval_line, log_cb=cb, progress_cb=progress_cb)

            cb("✨ 모든 작업이 정상 완료되었습니다.")
            await page.wait_for_timeout(500)
            return True, str(screenshot_path)

        except Exception as e:
            err_shot = SCREENSHOT_DIR / f"error_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            try:
                await page.screenshot(path=str(err_shot))
            except Exception:
                pass
            cb(f"❌ 오류 발생: {e}")
            raise e
        finally:
            await context.close()


def submit_sync(task_type: str, params: dict, log_cb=None, progress_cb=None):
    """GUI 백그라운드 스레드에서 호출하는 동기 래퍼"""
    return asyncio.run(run_submission(task_type, params, log_cb, progress_cb))
