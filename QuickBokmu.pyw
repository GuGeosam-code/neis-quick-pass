# -*- coding: utf-8 -*-
"""나이스 간편 복무·출장 상신 데스크톱 앱 (QuickBokmu.pyw)

- 다른 교사 PC에서도 별도 파이썬 설치 없이 단독 실행(.exe) 가능하도록 설계
- 학교별 일과표(schedule.json) 기반 교시별 원클릭 복무/출장 시간 자동 완성
- 개인정보 하드코딩 배제, %LOCALAPPDATA%\neis-automation 및 Windows 자격 증명 관리자(Keyring) 연동
"""
import calendar
import json
import os
import subprocess
import re
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import tkinter as tk
from tkinter import ttk, messagebox

if getattr(sys, "frozen", False):
    HERE = Path(sys.executable).resolve().parent
else:
    HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import keyring
import QuickBokmu_engine as engine

HOURS = [f"{h:02d}" for h in range(7, 23)]
MINUTES = [f"{m:02d}" for m in range(0, 60, 5)]
PERIOD_KEYS = ["1교시 후", "2교시 후", "3교시 후", "4교시 후", "5교시 후", "6교시 후", "7교시 후"]

STANDARD_PHRASES = {
    "bokmu_reason": [
        "가사",
        "개인 사유",
        "병원 진료",
        "치료 및 휴식",
        "건강검진",
        "은행 업무",
    ],
    "ot_reason": [
        "자율학습 지도",
        "수업 준비 및 생활기록부 정리",
        "평가 문항 검토 및 학년 업무",
        "학급 업무 및 진학 상담",
        "방과후 및 교과 지도 준비",
    ],
    "f41_place": [
        "자택 등",
        "자택 및 도서관",
        "도서관",
    ],
    "f41_reason": [
        "수업 연구 및 자율연수",
        "교과 연구 및 교재 개발",
        "수업 자료 개발 및 자기계발",
    ],
    "chuljang_place": [
        "대전광역시교육청",
        "대전교육연수원",
        "교육청",
        "교육연수원",
    ],
    "chuljang_reason": [
        "담당자 협의회 참석",
        "직무연수 참석",
        "워크숍 참석",
        "현장체험학습 학생 인솔",
        "진학 설명회 참석",
    ],
    "sp_reason": [
        "자녀 학교 공식 행사 참석",
        "미성년 자녀 병원 진료 동행",
        "가족 질병 간호",
        "경조사 참석",
        "자녀 돌봄",
    ],
}


def list_gpki_certificates():
    folder = Path(r"C:\GPKI\Certificate\class2")
    names = []
    if folder.is_dir():
        for f in sorted(folder.glob("*_sig.cer")):
            m = re.search(r"[가-힣]+", f.name)
            if m and m.group(0) not in names:
                names.append(m.group(0))
    return names


def find_office_by_url(url: str) -> str:
    for office, u in engine.OFFICE_NEIS_URLS.items():
        if u == url:
            return office
    return "대전광역시교육청"


class CalendarPopup(tk.Toplevel):
    """외부 패키지 없이 표준 calendar 모듈로 동작하는 미니 달력 팝업"""
    def __init__(self, master, target_var: tk.StringVar, anchor_widget=None, sync_end_var: tk.StringVar = None):
        super().__init__(master)
        self.target_var = target_var
        self.sync_end_var = sync_end_var
        self.title("날짜 선택")
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self.configure(bg="#FFFFFF", padx=8, pady=8)

        try:
            cur = datetime.strptime(target_var.get().strip(), "%Y-%m-%d").date()
        except Exception:
            cur = datetime.now().date()
        self.year = cur.year
        self.month = cur.month
        self.selected_date = cur

        self._build_ui()
        self._render_days()

        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        if anchor_widget is not None:
            x = anchor_widget.winfo_rootx()
            y = anchor_widget.winfo_rooty() + anchor_widget.winfo_height() + 4
            self.geometry(f"+{x}+{y}")

    def _build_ui(self):
        nav = tk.Frame(self, bg="#FFFFFF")
        nav.pack(fill=tk.X, pady=(0, 6))
        tk.Button(nav, text="◀", width=3, relief="flat", bg="#ECF0F1", command=self._prev_month).pack(side=tk.LEFT)
        self.ym_lbl = tk.Label(nav, text="", font=("맑은 고딕", 10, "bold"), bg="#FFFFFF", fg="#2C3E50")
        self.ym_lbl.pack(side=tk.LEFT, expand=True)
        tk.Button(nav, text="▶", width=3, relief="flat", bg="#ECF0F1", command=self._next_month).pack(side=tk.RIGHT)

        self.grid_frame = tk.Frame(self, bg="#FFFFFF")
        self.grid_frame.pack()

        footer = tk.Frame(self, bg="#FFFFFF")
        footer.pack(fill=tk.X, pady=(6, 0))
        tk.Button(footer, text="오늘 선택", font=("맑은 고딕", 8, "bold"), bg="#D6EAF8", fg="#1B4F72", relief="flat",
                  command=lambda: self._pick(datetime.now().date())).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        tk.Button(footer, text="닫기", font=("맑은 고딕", 8), bg="#ECEFF1", relief="flat",
                  command=self.destroy).pack(side=tk.RIGHT, padx=(3, 0))

    def _prev_month(self):
        if self.month == 1:
            self.year -= 1
            self.month = 12
        else:
            self.month -= 1
        self._render_days()

    def _next_month(self):
        if self.month == 12:
            self.year += 1
            self.month = 1
        else:
            self.month += 1
        self._render_days()

    def _render_days(self):
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.ym_lbl.config(text=f"{self.year}년 {self.month:02d}월")

        weekdays = ["일", "월", "화", "수", "목", "금", "토"]
        for i, wd in enumerate(weekdays):
            fg = "#E74C3C" if i == 0 else ("#2980B9" if i == 6 else "#5D6D7E")
            tk.Label(self.grid_frame, text=wd, width=3, font=("맑은 고딕", 8, "bold"), bg="#FFFFFF", fg=fg).grid(row=0, column=i, pady=(0, 3))

        cal = calendar.Calendar(firstweekday=6)  # 일요일 시작
        today = datetime.now().date()
        for r_idx, week in enumerate(cal.monthdatescalendar(self.year, self.month), start=1):
            for c_idx, d in enumerate(week):
                in_month = (d.month == self.month)
                bg = "#FFFFFF"
                fg = "#BDC3C7" if not in_month else ("#E74C3C" if c_idx == 0 else ("#2980B9" if c_idx == 6 else "#2C3E50"))
                font = ("맑은 고딕", 9)
                if d == self.selected_date:
                    bg = "#2980B9"
                    fg = "#FFFFFF"
                    font = ("맑은 고딕", 9, "bold")
                elif d == today:
                    bg = "#EBF5FB"
                    font = ("맑은 고딕", 9, "bold")
                tk.Button(
                    self.grid_frame,
                    text=str(d.day),
                    width=3,
                    relief="flat",
                    bg=bg,
                    fg=fg,
                    font=font,
                    activebackground="#AED6F1",
                    command=lambda picked=d: self._pick(picked),
                ).grid(row=r_idx, column=c_idx, padx=1, pady=1)

    def _pick(self, d):
        val = d.strftime("%Y-%m-%d")
        self.target_var.set(val)
        if self.sync_end_var is not None:
            try:
                cur_end = datetime.strptime(self.sync_end_var.get().strip(), "%Y-%m-%d").date()
                if cur_end < d:
                    self.sync_end_var.set(val)
            except Exception:
                self.sync_end_var.set(val)
        self.destroy()


class QuickBokmuApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("간편복무")
        self.geometry("720x660")
        self.minsize(680, 610)
        self._apply_window_icon()

        self.style = ttk.Style()
        self.style.theme_use("clam")
        self.style.configure(
            "Custom.Horizontal.TProgressbar",
            troughcolor="#E5E8E8",
            background="#2980B9",
            thickness=16,
        )
        self.style.configure(
            "Done.Horizontal.TProgressbar",
            troughcolor="#E5E8E8",
            background="#27AE60",
            thickness=16,
        )
        self.style.configure(
            "Err.Horizontal.TProgressbar",
            troughcolor="#E5E8E8",
            background="#E74C3C",
            thickness=16,
        )

        self.config_data = engine.load_config_safe()
        self.schedule_data = engine.load_schedule()
        self.history_data = engine.load_history()
        self.phrase_combos = {}
        self.is_running = False

        self._build_header()
        self._build_notebook()
        self._build_status_panel()
        self._check_initial_setup()

    def _apply_window_icon(self):
        base = Path(getattr(sys, "_MEIPASS", HERE))
        ico = base / "app_icon.ico"
        if ico.exists():
            try:
                self.iconbitmap(default=str(ico))
            except Exception:
                pass

    def _build_header(self):
        header_frame = tk.Frame(self, bg="#2C3E50", pady=10, padx=15)
        header_frame.pack(fill=tk.X)

        top_row = tk.Frame(header_frame, bg="#2C3E50")
        top_row.pack(fill=tk.X)

        title_lbl = tk.Label(
            top_row,
            text="🏫 간편복무",
            font=("맑은 고딕", 14, "bold"),
            fg="#ECF0F1",
            bg="#2C3E50",
        )
        title_lbl.pack(side=tk.LEFT, anchor="w")

        tk.Button(
            top_row,
            text="📜 상신 기록",
            font=("맑은 고딕", 9, "bold"),
            bg="#34495E",
            fg="#ECF0F1",
            activebackground="#4A6572",
            activeforeground="#FFFFFF",
            relief="flat",
            padx=10,
            pady=3,
            command=self._open_history_window,
        ).pack(side=tk.RIGHT)

        self.info_lbl = tk.Label(
            header_frame,
            text="",
            font=("맑은 고딕", 9),
            fg="#BDC3C7",
            bg="#2C3E50",
        )
        self.info_lbl.pack(anchor="w", pady=(2, 0))
        self._refresh_header_info()

    def _get_phrase_values(self, key: str) -> list:
        recent = self.history_data.get("recent_phrases", {}).get(key, [])
        defaults = STANDARD_PHRASES.get(key, [])
        merged = []
        for item in list(recent) + list(defaults):
            if item and item not in merged:
                merged.append(item)
        return merged

    def _make_phrase_combo(self, parent, key: str, var: tk.StringVar, default_fallback: str = ""):
        vals = self._get_phrase_values(key)
        cb = ttk.Combobox(parent, textvariable=var, values=vals, state="normal")
        cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        if not var.get():
            var.set(vals[0] if vals else default_fallback)
        self.phrase_combos[key] = cb
        return cb

    def _refresh_all_phrase_combos(self):
        for key, cb in self.phrase_combos.items():
            cb["values"] = self._get_phrase_values(key)

    def _open_history_window(self):
        win = tk.Toplevel(self)
        win.title("과거 상신 기록 (최근 50건)")
        win.geometry("720x420")
        win.transient(self)

        top = ttk.Frame(win, padding=(10, 8, 10, 4))
        top.pack(fill=tk.X)
        ttk.Label(top, text="항목을 더블클릭하면 해당 탭 입력란에 그대로 불러옵니다.", font=("맑은 고딕", 9), foreground="#5D6D7E").pack(side=tk.LEFT)
        ttk.Button(top, text="기록 비우기", command=lambda: self._clear_history(win)).pack(side=tk.RIGHT)

        cols = ("at", "mode", "type", "period", "time", "reason")
        tree = ttk.Treeview(win, columns=cols, show="headings", height=14)
        tree.heading("at", text="실행 일시")
        tree.heading("mode", text="구분")
        tree.heading("type", text="종류")
        tree.heading("period", text="기간")
        tree.heading("time", text="시간")
        tree.heading("reason", text="사유 / 목적")
        tree.column("at", width=115, anchor="center")
        tree.column("mode", width=55, anchor="center")
        tree.column("type", width=105, anchor="center")
        tree.column("period", width=110, anchor="center")
        tree.column("time", width=85, anchor="center")
        tree.column("reason", width=220, anchor="w")

        sb = ttk.Scrollbar(win, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0), pady=(0, 10))
        sb.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 10), pady=(0, 10))

        records = self.history_data.get("records", [])
        for idx, rec in enumerate(records):
            mode_txt = "연습" if rec.get("dry_run") else "상신"
            reason_disp = f"[{rec['place']}] {rec.get('reason', '')}" if rec.get("place") else rec.get("reason", "")
            tree.insert("", tk.END, iid=str(idx), values=(
                rec.get("submitted_at", ""),
                mode_txt,
                rec.get("kind", rec.get("task_type", "")),
                rec.get("period", ""),
                rec.get("time", ""),
                reason_disp,
            ))

        def on_dbl(_e):
            sel = tree.selection()
            if not sel:
                return
            rec = records[int(sel[0])]
            self._load_record_to_form(rec)
            win.destroy()

        tree.bind("<Double-1>", on_dbl)

    def _clear_history(self, win):
        if not messagebox.askyesno("확인", "저장된 과거 상신 기록과 최근 문구를 모두 초기화하시겠습니까?"):
            return
        self.history_data = {"recent_phrases": {}, "records": []}
        engine.save_history(self.history_data)
        self._refresh_all_phrase_combos()
        win.destroy()
        messagebox.showinfo("완료", "상신 기록이 초기화되었습니다.")

    def _load_record_to_form(self, rec: dict):
        t = rec.get("task_type", "")
        reason = rec.get("reason", "")
        place = rec.get("place", "")
        kind = rec.get("kind", "")
        line = rec.get("approval_line", "")
        if t == "복무":
            self.notebook.select(self.tab_bokmu)
            if kind:
                self.bokmu_kind.set(kind)
            self.bokmu_reason.set(reason)
            if line:
                self.bokmu_line.set(line)
        elif t == "초과근무":
            self.notebook.select(self.tab_overtime)
            if kind:
                self.ot_kind.set(kind)
            self.ot_reason.set(reason)
            if line:
                self.ot_line.set(line)
        elif t == "41조연수":
            self.notebook.select(self.tab_41)
            if place:
                self.f41_place.set(place)
            self.f41_reason.set(reason)
            if line:
                self.f41_line.set(line)
        elif t == "출장":
            self.notebook.select(self.tab_chuljang)
            if kind:
                self.chuljang_kind.set(kind)
            if "no_travel_fee" in rec:
                self.chuljang_travel_fee.set("부지급" if rec.get("no_travel_fee") else "지급")
            if "gov_car" in rec:
                self.chuljang_gov_car.set(bool(rec.get("gov_car")))
            if place:
                self.chuljang_place.set(place)
            self.chuljang_reason.set(reason)
            if line:
                self.chuljang_line.set(line)
        elif t == "특별휴가":
            self.notebook.select(self.tab_special)
            if kind:
                self.sp_kind.set(kind)
                self._toggle_child_row()
            self.sp_reason.set(reason)
            if line:
                self.sp_line.set(line)

    def _refresh_header_info(self):
        cert = self.config_data.get("cert_name") or "(미설정)"
        ws = self.schedule_data.get("work_start", "08:30")
        we = self.schedule_data.get("work_end", "16:30")
        self.info_lbl.config(text=f"인증서: {cert}  |  근무시간: {ws}~{we}")

    def _build_notebook(self):
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill=tk.X, expand=False, padx=10, pady=(8, 4))

        self.tab_bokmu = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_bokmu, text=" 📋 복무 ")
        self._init_bokmu_tab()

        self.tab_overtime = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_overtime, text=" ⏰ 초과근무 ")
        self._init_overtime_tab()

        self.tab_41 = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_41, text=" 📚 41조연수 ")
        self._init_41_tab()

        self.tab_chuljang = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_chuljang, text=" 🚗 출장 ")
        self._init_chuljang_tab()

        self.tab_special = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_special, text=" 🎁 특별휴가 ")
        self._init_special_tab()

        self.tab_schedule = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_schedule, text=" 🕒 일과표 ")
        self._init_schedule_tab()

        self.tab_settings = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_settings, text=" ⚙️ 설정 ")
        self._init_settings_tab()

        self.tab_help = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(self.tab_help, text=" ❓ 도움말 ")
        self._init_help_tab()

    def _open_calendar(self, target_var: tk.StringVar, anchor_widget=None, sync_end_var: tk.StringVar = None):
        CalendarPopup(self, target_var, anchor_widget=anchor_widget, sync_end_var=sync_end_var)

    def _add_cal_btn(self, parent, target_var: tk.StringVar, sync_end_var: tk.StringVar = None):
        btn = ttk.Button(parent, text="📅", width=3)
        btn.configure(command=lambda b=btn: self._open_calendar(target_var, anchor_widget=b, sync_end_var=sync_end_var))
        btn.pack(side=tk.LEFT, padx=(2, 4))
        return btn

    def _check_initial_setup(self):
        """최초 실행 시 인증서/암호가 미설정이면 설정 탭을 자동으로 오픈"""
        cert = self.config_data.get("cert_name", "").strip()
        has_pw = bool(keyring.get_password(engine.KEYRING_SERVICE, cert)) if cert else False
        if not cert or not has_pw:
            self.notebook.select(self.tab_settings)
            self.log("ℹ️ 최초 설정이 필요합니다. [환경 및 자격증명] 탭에서 인증서와 비밀번호를 저장해 주세요.")

    # ─────────────────────────────────────────────────────────────
    # [탭 1] 복무 신청 화면 (일과표 연동)
    # ─────────────────────────────────────────────────────────────
    def _init_bokmu_tab(self):
        t = self.tab_bokmu

        # 1. 일과표 기반 원클릭 템플릿 바
        self.bokmu_tpl_frame = ttk.LabelFrame(t, text=" 우리 학교 일과표 원클릭 (클릭 시 시간 자동 완성) ", padding=8)
        self.bokmu_tpl_frame.pack(fill=tk.X, pady=(0, 10))
        self._build_bokmu_schedule_buttons()

        # 2. 복무 구분 (시간 복무 + 종일 연가/병가/공가)
        k_frame = ttk.Frame(t)
        k_frame.pack(fill=tk.X, pady=(4, 2))
        ttk.Label(k_frame, text="복무 구분:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.bokmu_kind = tk.StringVar(value="조퇴")
        for k in ["조퇴", "외출", "지각", "병조퇴", "병외출", "병지각"]:
            ttk.Radiobutton(k_frame, text=k, value=k, variable=self.bokmu_kind, command=self._on_bokmu_kind_change).pack(side=tk.LEFT, padx=4)

        k_frame2 = ttk.Frame(t)
        k_frame2.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(k_frame2, text="", width=10).pack(side=tk.LEFT)
        for k in ["연가", "병가", "공가"]:
            ttk.Radiobutton(k_frame2, text=k, value=k, variable=self.bokmu_kind, command=self._on_bokmu_kind_change).pack(side=tk.LEFT, padx=4)
        ttk.Label(k_frame2, text=" (연가·병가: 종일/다일 · 공가: 시간/종일)", foreground="#7F8C8D").pack(side=tk.LEFT, padx=(4, 0))

        # 3. 날짜 (단일일 또는 다일 기간)
        d_frame = ttk.Frame(t)
        d_frame.pack(fill=tk.X, pady=4)
        ttk.Label(d_frame, text="신청 기간:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        today_str = datetime.now().strftime("%Y-%m-%d")
        self.bokmu_date = tk.StringVar(value=today_str)
        self.bokmu_end_date = tk.StringVar(value=today_str)
        ttk.Entry(d_frame, textvariable=self.bokmu_date, width=11).pack(side=tk.LEFT)
        self._add_cal_btn(d_frame, self.bokmu_date, sync_end_var=self.bokmu_end_date)
        ttk.Label(d_frame, text="~").pack(side=tk.LEFT, padx=2)
        ttk.Entry(d_frame, textvariable=self.bokmu_end_date, width=11).pack(side=tk.LEFT, padx=(4, 0))
        self._add_cal_btn(d_frame, self.bokmu_end_date)
        ttk.Button(d_frame, text="오늘", command=lambda: (self.bokmu_date.set(datetime.now().strftime("%Y-%m-%d")), self.bokmu_end_date.set(datetime.now().strftime("%Y-%m-%d")))).pack(side=tk.LEFT, padx=2)
        ttk.Button(d_frame, text="내일", command=lambda: (self.bokmu_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")), self.bokmu_end_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")))).pack(side=tk.LEFT, padx=2)

        # 4. 시간
        time_frame = ttk.Frame(t)
        time_frame.pack(fill=tk.X, pady=4)
        ttk.Label(time_frame, text="신청 시간:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)

        self.bokmu_sh = ttk.Combobox(time_frame, values=HOURS, width=4, state="readonly")
        self.bokmu_sm = ttk.Combobox(time_frame, values=MINUTES, width=4, state="readonly")
        self.bokmu_sh.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=":").pack(side=tk.LEFT, padx=2)
        self.bokmu_sm.pack(side=tk.LEFT)

        ttk.Label(time_frame, text=" ~ ").pack(side=tk.LEFT, padx=6)

        self.bokmu_eh = ttk.Combobox(time_frame, values=HOURS, width=4, state="readonly")
        self.bokmu_em = ttk.Combobox(time_frame, values=MINUTES, width=4, state="readonly")
        self.bokmu_eh.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=":").pack(side=tk.LEFT, padx=2)
        self.bokmu_em.pack(side=tk.LEFT)

        # 기본 시간 세팅 (6교시 후 ~ 퇴근)
        default_st = self.schedule_data.get("periods", {}).get("6교시 후", "15:10")
        default_et = self.schedule_data.get("work_end", "16:30")
        self._set_bokmu_time(default_st, default_et)

        # 5. 사유
        r_frame = ttk.Frame(t)
        r_frame.pack(fill=tk.X, pady=6)
        ttk.Label(r_frame, text="사유/용무:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.bokmu_reason = tk.StringVar(value="")
        self._make_phrase_combo(r_frame, "bokmu_reason", self.bokmu_reason, "개인 사유")

        # 6. 결재선
        l_frame = ttk.Frame(t)
        l_frame.pack(fill=tk.X, pady=4)
        ttk.Label(l_frame, text="적용 결재선:", width=10).pack(side=tk.LEFT)
        self.bokmu_line = tk.StringVar(value=self.config_data.get("approval_line", "조퇴"))
        ttk.Entry(l_frame, textvariable=self.bokmu_line, width=15).pack(side=tk.LEFT)
        ttk.Label(l_frame, text=" (조퇴·외출·지각 / 연가·병가·공가 자동 전환)", foreground="#7F8C8D").pack(side=tk.LEFT)

        # 7. 실행 버튼
        act_frame = ttk.Frame(t)
        act_frame.pack(fill=tk.X, pady=(10, 2))
        ttk.Button(act_frame, text="🧪 연습 (미상신)", command=lambda: self._start_action("복무", dry_run=True)).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        submit_btn = tk.Button(
            act_frame,
            text="🚀 결재 상신",
            bg="#27AE60",
            fg="white",
            font=("맑은 고딕", 10, "bold"),
            command=lambda: self._start_action("복무", dry_run=False),
        )
        submit_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

    def _build_bokmu_schedule_buttons(self):
        for w in self.bokmu_tpl_frame.winfo_children():
            w.destroy()

        periods = self.schedule_data.get("periods", {})
        ws = self.schedule_data.get("work_start", "08:30")
        we = self.schedule_data.get("work_end", "16:30")
        ls = self.schedule_data.get("lunch_start", "12:20")
        le = self.schedule_data.get("lunch_end", "13:20")

        row1 = ttk.Frame(self.bokmu_tpl_frame)
        row1.pack(fill=tk.X, pady=(0, 4))
        for pkey in ("4교시 후", "5교시 후", "6교시 후"):
            st = periods.get(pkey, "15:10")
            ttk.Button(
                row1,
                text=f"{pkey} 조퇴 ({st}~)",
                command=lambda s=st, e=we: self._apply_bokmu_tpl("조퇴", s, e, "개인 사유"),
            ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

        row2 = ttk.Frame(self.bokmu_tpl_frame)
        row2.pack(fill=tk.X)
        ttk.Button(
            row2,
            text=f"점심 외출 ({ls}~{le})",
            command=lambda s=ls, e=le: self._apply_bokmu_tpl("외출", s, e, "개인 용무"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

        late_end = engine.add_minutes_hm(ws, 60)
        ttk.Button(
            row2,
            text=f"오전 지각 ({ws}~{late_end})",
            command=lambda s=ws, e=late_end: self._apply_bokmu_tpl("지각", s, e, "개인 사유"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

        hosp_st = periods.get("5교시 후", "14:10")
        ttk.Button(
            row2,
            text=f"병원 조퇴 ({hosp_st}~)",
            command=lambda s=hosp_st, e=we: self._apply_bokmu_tpl("병조퇴", s, e, "병원 진료"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

    def _on_bokmu_kind_change(self):
        kind = self.bokmu_kind.get()
        if kind in ("연가", "병가", "공가"):
            ws = self.schedule_data.get("work_start", "08:30")
            we = self.schedule_data.get("work_end", "16:30")
            self._set_bokmu_time(ws, we)
            leave_line = self.config_data.get("approval_line_leave") or self.config_data.get("approval_line_special") or "휴가"
            self.bokmu_line.set(leave_line)
        else:
            self.bokmu_line.set(self.config_data.get("approval_line") or "조퇴")

    def _set_bokmu_time(self, st: str, et: str):
        sh, sm = engine.round_to_step(st).split(":")
        eh, em = engine.round_to_step(et).split(":")
        self.bokmu_sh.set(sh)
        self.bokmu_sm.set(sm)
        self.bokmu_eh.set(eh)
        self.bokmu_em.set(em)

    def _apply_bokmu_tpl(self, kind, st, et, reason):
        self.bokmu_kind.set(kind)
        self._on_bokmu_kind_change()
        self._set_bokmu_time(st, et)
        self.bokmu_reason.set(reason)

    # ─────────────────────────────────────────────────────────────
    # [탭 2] 특별휴가 신청 화면 (가족돌봄휴가 등 · 결재선 기본: 휴가)
    # ─────────────────────────────────────────────────────────────
    def _init_special_tab(self):
        t = self.tab_special

        tpl_frame = ttk.LabelFrame(t, text=" 자주 쓰는 특별휴가 (클릭 시 자동 완성) ", padding=8)
        tpl_frame.pack(fill=tk.X, pady=(0, 10))
        ws = self.schedule_data.get("work_start", "08:00")
        we = self.schedule_data.get("work_end", "16:00")
        btn_box = ttk.Frame(tpl_frame)
        btn_box.pack(fill=tk.X)
        ttk.Button(
            btn_box,
            text="자녀 학교행사(유급)",
            command=lambda: self._apply_special_tpl("가족돌봄휴가(유급)", self.schedule_data.get("work_start", "08:00"), self.schedule_data.get("work_end", "16:00"), "자녀 학교 행사 참석"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(
            btn_box,
            text="자녀 병원진료(유급)",
            command=lambda: self._apply_special_tpl("가족돌봄휴가(유급)", self.schedule_data.get("work_start", "08:00"), self.schedule_data.get("work_end", "16:00"), "자녀 병원 진료 동행"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(
            btn_box,
            text="가족돌봄(무급)",
            command=lambda: self._apply_special_tpl("가족돌봄휴가(무급)", self.schedule_data.get("work_start", "08:00"), self.schedule_data.get("work_end", "16:00"), "가족 돌봄"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(
            btn_box,
            text="경조사휴가",
            command=lambda: self._apply_special_tpl("경조사휴가", self.schedule_data.get("work_start", "08:00"), self.schedule_data.get("work_end", "16:00"), "경조사 참석"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

        k_frame = ttk.Frame(t)
        k_frame.pack(fill=tk.X, pady=4)
        ttk.Label(k_frame, text="휴가 구분:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.sp_kind = ttk.Combobox(
            k_frame,
            values=[
                "가족돌봄휴가(유급)",
                "가족돌봄휴가(무급)",
                "경조사휴가",
                "학습휴가",
                "장기재직휴가",
                "포상휴가",
                "육아시간",
                "모성보호시간",
                "여성보건휴가",
                "임신검진휴가",
                "임신검진동행휴가",
                "기타특별휴가",
            ],
            width=24,
            state="readonly",
        )
        self.sp_kind.set("가족돌봄휴가(유급)")
        self.sp_kind.pack(side=tk.LEFT)
        self.sp_kind.bind("<<ComboboxSelected>>", lambda _e: self._toggle_child_row())

        # 육아시간 전용 옵션 행 (육아시간 선택 시에만 표시)
        self.sp_child_frame = ttk.Frame(t)
        ttk.Label(self.sp_child_frame, text="대상 자녀:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.sp_child = tk.StringVar(value="")
        ttk.Entry(self.sp_child_frame, textvariable=self.sp_child, width=14).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Label(self.sp_child_frame, text="(1명이면 비움)", foreground="#7F8C8D").pack(side=tk.LEFT, padx=(0, 8))
        self.sp_over8 = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.sp_child_frame, text="만8세 초과·초2 이하", variable=self.sp_over8).pack(side=tk.LEFT)

        self.sp_date_frame = ttk.Frame(t)
        d_frame = self.sp_date_frame
        d_frame.pack(fill=tk.X, pady=4)
        ttk.Label(d_frame, text="신청 기간:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        today = datetime.now().strftime("%Y-%m-%d")
        self.sp_start_date = tk.StringVar(value=today)
        self.sp_end_date = tk.StringVar(value=today)
        ttk.Entry(d_frame, textvariable=self.sp_start_date, width=11).pack(side=tk.LEFT)
        self._add_cal_btn(d_frame, self.sp_start_date, sync_end_var=self.sp_end_date)
        ttk.Label(d_frame, text="~").pack(side=tk.LEFT, padx=2)
        ttk.Entry(d_frame, textvariable=self.sp_end_date, width=11).pack(side=tk.LEFT, padx=(4, 0))
        self._add_cal_btn(d_frame, self.sp_end_date)
        ttk.Button(d_frame, text="오늘", command=lambda: (self.sp_start_date.set(datetime.now().strftime("%Y-%m-%d")), self.sp_end_date.set(datetime.now().strftime("%Y-%m-%d")))).pack(side=tk.LEFT, padx=2)
        ttk.Button(d_frame, text="내일", command=lambda: (self.sp_start_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")), self.sp_end_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")))).pack(side=tk.LEFT, padx=2)

        time_frame = ttk.Frame(t)
        time_frame.pack(fill=tk.X, pady=4)
        ttk.Label(time_frame, text="신청 시간:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.sp_sh = ttk.Combobox(time_frame, values=HOURS, width=4, state="readonly")
        self.sp_sm = ttk.Combobox(time_frame, values=MINUTES, width=4, state="readonly")
        self.sp_sh.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=":").pack(side=tk.LEFT, padx=2)
        self.sp_sm.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=" ~ ").pack(side=tk.LEFT, padx=6)
        self.sp_eh = ttk.Combobox(time_frame, values=HOURS, width=4, state="readonly")
        self.sp_em = ttk.Combobox(time_frame, values=MINUTES, width=4, state="readonly")
        self.sp_eh.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=":").pack(side=tk.LEFT, padx=2)
        self.sp_em.pack(side=tk.LEFT)
        self._set_sp_time(ws, we)

        r_frame = ttk.Frame(t)
        r_frame.pack(fill=tk.X, pady=6)
        ttk.Label(r_frame, text="사유/용무:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.sp_reason = tk.StringVar(value="")
        self._make_phrase_combo(r_frame, "sp_reason", self.sp_reason, "자녀 학교 공식 행사 참석")

        l_frame = ttk.Frame(t)
        l_frame.pack(fill=tk.X, pady=4)
        ttk.Label(l_frame, text="적용 결재선:", width=11).pack(side=tk.LEFT)
        self.sp_line = tk.StringVar(value=self.config_data.get("approval_line_special", "휴가"))
        ttk.Entry(l_frame, textvariable=self.sp_line, width=15).pack(side=tk.LEFT)
        ttk.Label(l_frame, text=" (나이스 개인결재선 프리셋)", foreground="#7F8C8D").pack(side=tk.LEFT)

        act_frame = ttk.Frame(t)
        act_frame.pack(fill=tk.X, pady=(10, 2))
        ttk.Button(act_frame, text="🧪 연습 (미상신)", command=lambda: self._start_action("특별휴가", dry_run=True)).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        tk.Button(
            act_frame,
            text="🚀 결재 상신",
            bg="#16A085",
            fg="white",
            font=("맑은 고딕", 10, "bold"),
            command=lambda: self._start_action("특별휴가", dry_run=False),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

    def _set_sp_time(self, st: str, et: str):
        sh, sm = engine.round_to_step(st).split(":")
        eh, em = engine.round_to_step(et).split(":")
        self.sp_sh.set(sh)
        self.sp_sm.set(sm)
        self.sp_eh.set(eh)
        self.sp_em.set(em)

    def _toggle_child_row(self):
        if self.sp_kind.get() == "육아시간":
            self.sp_child_frame.pack(fill=tk.X, pady=4, before=self.sp_date_frame)
        else:
            self.sp_child_frame.pack_forget()

    def _apply_special_tpl(self, kind: str, st: str, et: str, reason: str):
        self.sp_kind.set(kind)
        self._toggle_child_row()
        self._set_sp_time(st, et)
        self.sp_reason.set(reason)

    # ─────────────────────────────────────────────────────────────
    # [탭 3] 초과근무 신청 화면 (결재선 기본: 조퇴)
    # ─────────────────────────────────────────────────────────────
    def _init_overtime_tab(self):
        t = self.tab_overtime

        self.ot_tpl_frame = ttk.LabelFrame(t, text=" 빠른 선택 (퇴근시각 기준) ", padding=8)
        self.ot_tpl_frame.pack(fill=tk.X, pady=(0, 10))
        self._build_overtime_buttons()

        k_frame = ttk.Frame(t)
        k_frame.pack(fill=tk.X, pady=4)
        ttk.Label(k_frame, text="근무 종별:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.ot_kind = tk.StringVar(value="시간외 근무")
        ttk.Radiobutton(k_frame, text="시간외 근무", value="시간외 근무", variable=self.ot_kind).pack(side=tk.LEFT, padx=4)
        ttk.Radiobutton(k_frame, text="휴일 근무", value="휴일 근무", variable=self.ot_kind).pack(side=tk.LEFT, padx=4)

        d_frame = ttk.Frame(t)
        d_frame.pack(fill=tk.X, pady=4)
        ttk.Label(d_frame, text="초과근무일:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.ot_date = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        ttk.Entry(d_frame, textvariable=self.ot_date, width=12).pack(side=tk.LEFT)
        self._add_cal_btn(d_frame, self.ot_date)
        ttk.Button(d_frame, text="오늘", command=lambda: self.ot_date.set(datetime.now().strftime("%Y-%m-%d"))).pack(side=tk.LEFT, padx=2)
        ttk.Button(d_frame, text="내일", command=lambda: self.ot_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"))).pack(side=tk.LEFT, padx=2)

        time_frame = ttk.Frame(t)
        time_frame.pack(fill=tk.X, pady=4)
        ttk.Label(time_frame, text="신청 시간:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.ot_sh = ttk.Combobox(time_frame, values=HOURS, width=4, state="readonly")
        self.ot_sm = ttk.Combobox(time_frame, values=MINUTES, width=4, state="readonly")
        self.ot_sh.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=":").pack(side=tk.LEFT, padx=2)
        self.ot_sm.pack(side=tk.LEFT)

        ttk.Label(time_frame, text=" ~ ").pack(side=tk.LEFT, padx=6)

        self.ot_eh = ttk.Combobox(time_frame, values=HOURS, width=4, state="readonly")
        self.ot_em = ttk.Combobox(time_frame, values=MINUTES, width=4, state="readonly")
        self.ot_eh.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=":").pack(side=tk.LEFT, padx=2)
        self.ot_em.pack(side=tk.LEFT)

        we = self.schedule_data.get("work_end", "16:00")
        self._set_ot_time(we, engine.add_minutes_hm(we, 120))

        r_frame = ttk.Frame(t)
        r_frame.pack(fill=tk.X, pady=6)
        ttk.Label(r_frame, text="하여야 할 일:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.ot_reason = tk.StringVar(value="")
        self._make_phrase_combo(r_frame, "ot_reason", self.ot_reason, "자율학습 지도")

        l_frame = ttk.Frame(t)
        l_frame.pack(fill=tk.X, pady=4)
        ttk.Label(l_frame, text="적용 결재선:", width=11).pack(side=tk.LEFT)
        self.ot_line = tk.StringVar(value=self.config_data.get("approval_line_overtime", "조퇴"))
        ttk.Entry(l_frame, textvariable=self.ot_line, width=15).pack(side=tk.LEFT)
        ttk.Label(l_frame, text=" (나이스 개인결재선 프리셋)", foreground="#7F8C8D").pack(side=tk.LEFT)

        act_frame = ttk.Frame(t)
        act_frame.pack(fill=tk.X, pady=(10, 2))
        ttk.Button(act_frame, text="🧪 연습 (미상신)", command=lambda: self._start_action("초과근무", dry_run=True)).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        tk.Button(
            act_frame,
            text="🚀 결재 상신",
            bg="#D35400",
            fg="white",
            font=("맑은 고딕", 10, "bold"),
            command=lambda: self._start_action("초과근무", dry_run=False),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

    def _build_overtime_buttons(self):
        for w in self.ot_tpl_frame.winfo_children():
            w.destroy()
        we = self.schedule_data.get("work_end", "16:00")
        row = ttk.Frame(self.ot_tpl_frame)
        row.pack(fill=tk.X)
        for h in (1, 2, 3, 4, 5):
            end_t = engine.add_minutes_hm(we, h * 60)
            ttk.Button(
                row,
                text=f"{h}시간 ({we}~{end_t})",
                command=lambda s=we, e=end_t: self._apply_ot_tpl(s, e),
            ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

    def _set_ot_time(self, st: str, et: str):
        sh, sm = engine.round_to_step(st).split(":")
        eh, em = engine.round_to_step(et).split(":")
        self.ot_sh.set(sh)
        self.ot_sm.set(sm)
        self.ot_eh.set(eh)
        self.ot_em.set(em)

    def _apply_ot_tpl(self, st: str, et: str):
        self.ot_kind.set("시간외 근무")
        self._set_ot_time(st, et)

    # ─────────────────────────────────────────────────────────────
    # [탭 3] 41조연수 신청 화면 (결재선 기본: 연구)
    # ─────────────────────────────────────────────────────────────
    def _init_41_tab(self):
        t = self.tab_41

        tpl_frame = ttk.LabelFrame(t, text=" 자주 쓰는 41조연수 (클릭 시 자동 완성) ", padding=8)
        tpl_frame.pack(fill=tk.X, pady=(0, 10))
        btn_box = ttk.Frame(tpl_frame)
        btn_box.pack(fill=tk.X)
        ttk.Button(
            btn_box,
            text="자택 자율연수",
            command=lambda: self._apply_41_tpl("자택 등", "수업연구 및 자율연수"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
        ttk.Button(
            btn_box,
            text="교재·교과 연구",
            command=lambda: self._apply_41_tpl("도서관 및 자택", "교과 연구 및 교재 개발"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)

        d_frame = ttk.Frame(t)
        d_frame.pack(fill=tk.X, pady=4)
        ttk.Label(d_frame, text="연수 기간:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        today = datetime.now().strftime("%Y-%m-%d")
        self.f41_start_date = tk.StringVar(value=today)
        self.f41_end_date = tk.StringVar(value=today)
        ttk.Entry(d_frame, textvariable=self.f41_start_date, width=11).pack(side=tk.LEFT)
        self._add_cal_btn(d_frame, self.f41_start_date, sync_end_var=self.f41_end_date)
        ttk.Label(d_frame, text="~").pack(side=tk.LEFT, padx=2)
        ttk.Entry(d_frame, textvariable=self.f41_end_date, width=11).pack(side=tk.LEFT, padx=(4, 0))
        self._add_cal_btn(d_frame, self.f41_end_date)
        ttk.Button(d_frame, text="오늘", command=lambda: (self.f41_start_date.set(datetime.now().strftime("%Y-%m-%d")), self.f41_end_date.set(datetime.now().strftime("%Y-%m-%d")))).pack(side=tk.LEFT, padx=2)
        ttk.Button(d_frame, text="내일", command=lambda: (self.f41_start_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")), self.f41_end_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")))).pack(side=tk.LEFT, padx=2)

        p_frame = ttk.Frame(t)
        p_frame.pack(fill=tk.X, pady=6)
        ttk.Label(p_frame, text="목적지:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.f41_place = tk.StringVar(value="")
        self._make_phrase_combo(p_frame, "f41_place", self.f41_place, "자택 등")

        r_frame = ttk.Frame(t)
        r_frame.pack(fill=tk.X, pady=6)
        ttk.Label(r_frame, text="사유/용무:", width=11, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.f41_reason = tk.StringVar(value="")
        self._make_phrase_combo(r_frame, "f41_reason", self.f41_reason, "수업 연구 및 자율연수")

        l_frame = ttk.Frame(t)
        l_frame.pack(fill=tk.X, pady=4)
        ttk.Label(l_frame, text="적용 결재선:", width=11).pack(side=tk.LEFT)
        self.f41_line = tk.StringVar(value=self.config_data.get("approval_line_41", "연구"))
        ttk.Entry(l_frame, textvariable=self.f41_line, width=15).pack(side=tk.LEFT)
        ttk.Label(l_frame, text=" (나이스 개인결재선 프리셋)", foreground="#7F8C8D").pack(side=tk.LEFT)

        act_frame = ttk.Frame(t)
        act_frame.pack(fill=tk.X, pady=(10, 2))
        ttk.Button(act_frame, text="🧪 연습 (미상신)", command=lambda: self._start_action("41조연수", dry_run=True)).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        tk.Button(
            act_frame,
            text="🚀 결재 상신",
            bg="#8E44AD",
            fg="white",
            font=("맑은 고딕", 10, "bold"),
            command=lambda: self._start_action("41조연수", dry_run=False),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

    def _apply_41_tpl(self, place: str, reason: str):
        self.f41_place.set(place)
        self.f41_reason.set(reason)

    # ─────────────────────────────────────────────────────────────
    # [탭 4] 출장 신청 화면
    # ─────────────────────────────────────────────────────────────
    def _init_chuljang_tab(self):
        t = self.tab_chuljang

        tpl_frame = ttk.LabelFrame(t, text=" 자주 쓰는 출장 (클릭 시 자동 완성) ", padding=8)
        tpl_frame.pack(fill=tk.X, pady=(0, 10))

        btn_box = ttk.Frame(tpl_frame)
        btn_box.pack(fill=tk.X)
        ttk.Button(
            btn_box,
            text="교육청 회의",
            command=lambda: self._apply_chuljang_tpl("국내출장(관내)", "15:00", "17:00", "교육청", "담당자 협의회 참석"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
        ttk.Button(
            btn_box,
            text="연수원 연수",
            command=lambda: self._apply_chuljang_tpl("국내출장(관내)", "14:00", "17:00", "교육연수원", "직무연수 참석"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
        ttk.Button(
            btn_box,
            text="관외 종일출장",
            command=lambda: self._apply_chuljang_tpl(
                "국내출장(관외)",
                self.schedule_data.get("work_start", "08:30"),
                self.schedule_data.get("work_end", "16:30"),
                "",
                "워크숍 참석",
            ),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)

        k_frame = ttk.Frame(t)
        k_frame.pack(fill=tk.X, pady=4)
        ttk.Label(k_frame, text="출장 구분:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.chuljang_kind = tk.StringVar(value="국내출장(관내)")
        ttk.Radiobutton(k_frame, text="관내출장", value="국내출장(관내)", variable=self.chuljang_kind, command=self._on_chuljang_kind_change).pack(side=tk.LEFT, padx=4)
        ttk.Radiobutton(k_frame, text="관외출장", value="국내출장(관외)", variable=self.chuljang_kind, command=self._on_chuljang_kind_change).pack(side=tk.LEFT, padx=4)
        ttk.Label(k_frame, text="|", foreground="#BDC3C7").pack(side=tk.LEFT, padx=6)
        self.chuljang_travel_fee = tk.StringVar(value="지급")
        ttk.Radiobutton(k_frame, text="여비지급", value="지급", variable=self.chuljang_travel_fee).pack(side=tk.LEFT, padx=3)
        ttk.Radiobutton(k_frame, text="여비부지급", value="부지급", variable=self.chuljang_travel_fee).pack(side=tk.LEFT, padx=3)
        ttk.Label(k_frame, text="|", foreground="#BDC3C7").pack(side=tk.LEFT, padx=6)
        self.chuljang_gov_car = tk.BooleanVar(value=False)
        ttk.Checkbutton(k_frame, text="공용차량 이용", variable=self.chuljang_gov_car).pack(side=tk.LEFT, padx=3)

        d_frame = ttk.Frame(t)
        d_frame.pack(fill=tk.X, pady=4)
        ttk.Label(d_frame, text="출장 기간:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        today = datetime.now().strftime("%Y-%m-%d")
        self.chuljang_start_date = tk.StringVar(value=today)
        self.chuljang_end_date = tk.StringVar(value=today)
        ttk.Entry(d_frame, textvariable=self.chuljang_start_date, width=11).pack(side=tk.LEFT)
        self._add_cal_btn(d_frame, self.chuljang_start_date, sync_end_var=self.chuljang_end_date)
        ttk.Label(d_frame, text="~").pack(side=tk.LEFT, padx=2)
        ttk.Entry(d_frame, textvariable=self.chuljang_end_date, width=11).pack(side=tk.LEFT, padx=(4, 0))
        self._add_cal_btn(d_frame, self.chuljang_end_date)
        ttk.Button(d_frame, text="오늘", command=lambda: (self.chuljang_start_date.set(datetime.now().strftime("%Y-%m-%d")), self.chuljang_end_date.set(datetime.now().strftime("%Y-%m-%d")))).pack(side=tk.LEFT, padx=2)
        ttk.Button(d_frame, text="내일", command=lambda: (self.chuljang_start_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")), self.chuljang_end_date.set((datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")))).pack(side=tk.LEFT, padx=2)

        time_frame = ttk.Frame(t)
        time_frame.pack(fill=tk.X, pady=4)
        ttk.Label(time_frame, text="출장 시간:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)

        self.chuljang_sh = ttk.Combobox(time_frame, values=HOURS, width=4, state="readonly")
        self.chuljang_sm = ttk.Combobox(time_frame, values=MINUTES, width=4, state="readonly")
        self.chuljang_sh.set("14")
        self.chuljang_sm.set("00")
        self.chuljang_sh.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=":").pack(side=tk.LEFT, padx=2)
        self.chuljang_sm.pack(side=tk.LEFT)

        ttk.Label(time_frame, text=" ~ ").pack(side=tk.LEFT, padx=6)

        self.chuljang_eh = ttk.Combobox(time_frame, values=HOURS, width=4, state="readonly")
        self.chuljang_em = ttk.Combobox(time_frame, values=MINUTES, width=4, state="readonly")
        self.chuljang_eh.set("17")
        self.chuljang_em.set("00")
        self.chuljang_eh.pack(side=tk.LEFT)
        ttk.Label(time_frame, text=":").pack(side=tk.LEFT, padx=2)
        self.chuljang_em.pack(side=tk.LEFT)

        p_frame = ttk.Frame(t)
        p_frame.pack(fill=tk.X, pady=4)
        ttk.Label(p_frame, text="출장지:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.chuljang_place = tk.StringVar(value="")
        self._make_phrase_combo(p_frame, "chuljang_place", self.chuljang_place, "대전광역시교육청")

        r_frame = ttk.Frame(t)
        r_frame.pack(fill=tk.X, pady=4)
        ttk.Label(r_frame, text="출장 목적:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.chuljang_reason = tk.StringVar(value="")
        self._make_phrase_combo(r_frame, "chuljang_reason", self.chuljang_reason, "담당자 협의회 참석")

        comp_frame = ttk.Frame(t)
        comp_frame.pack(fill=tk.X, pady=4)
        ttk.Label(comp_frame, text="동반 출장자:", width=10, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.chuljang_companions = tk.StringVar(value="")
        ttk.Entry(comp_frame, textvariable=self.chuljang_companions, width=24).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(comp_frame, text=" (선택 · 쉼표 구분, 예: 홍길동, 김영희)", foreground="#7F8C8D").pack(side=tk.LEFT)

        l_frame = ttk.Frame(t)
        l_frame.pack(fill=tk.X, pady=4)
        ttk.Label(l_frame, text="적용 결재선:", width=10).pack(side=tk.LEFT)
        self.chuljang_line = tk.StringVar(value=self.config_data.get("approval_line_in", "출장"))
        ttk.Entry(l_frame, textvariable=self.chuljang_line, width=15).pack(side=tk.LEFT)
        ttk.Label(l_frame, text=" (나이스 개인결재선 프리셋)", foreground="#7F8C8D").pack(side=tk.LEFT)

        act_frame = ttk.Frame(t)
        act_frame.pack(fill=tk.X, pady=(10, 2))
        ttk.Button(act_frame, text="🧪 연습 (미상신)", command=lambda: self._start_action("출장", dry_run=True)).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        submit_btn = tk.Button(
            act_frame,
            text="🚀 결재 상신",
            bg="#2980B9",
            fg="white",
            font=("맑은 고딕", 10, "bold"),
            command=lambda: self._start_action("출장", dry_run=False),
        )
        submit_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

    def _on_chuljang_kind_change(self):
        kind = self.chuljang_kind.get()
        if "관외" in kind:
            ws_h, ws_m = engine.round_to_step(self.schedule_data.get("work_start", "08:30")).split(":")
            we_h, we_m = engine.round_to_step(self.schedule_data.get("work_end", "16:30")).split(":")
            self.chuljang_sh.set(ws_h)
            self.chuljang_sm.set(ws_m)
            self.chuljang_eh.set(we_h)
            self.chuljang_em.set(we_m)
            self.chuljang_line.set(self.config_data.get("approval_line_out", "출장"))
        else:
            self.chuljang_line.set(self.config_data.get("approval_line_in", "출장"))

    def _apply_chuljang_tpl(self, kind, st, et, place, reason):
        self.chuljang_kind.set(kind)
        sh, sm = engine.round_to_step(st).split(":")
        eh, em = engine.round_to_step(et).split(":")
        self.chuljang_sh.set(sh)
        self.chuljang_sm.set(sm)
        self.chuljang_eh.set(eh)
        self.chuljang_em.set(em)
        self.chuljang_place.set(place)
        self.chuljang_reason.set(reason)
        if "관외" in kind:
            self.chuljang_line.set(self.config_data.get("approval_line_out", "출장"))
        else:
            self.chuljang_line.set(self.config_data.get("approval_line_in", "출장"))

    # ─────────────────────────────────────────────────────────────
    # [탭 3] 일과표 설정 화면 (schedule.json)
    # ─────────────────────────────────────────────────────────────
    def _make_hm_picker(self, parent, hm_str: str):
        h, m = engine.round_to_step(hm_str).split(":")
        cb_h = ttk.Combobox(parent, values=HOURS, width=4, state="readonly")
        cb_m = ttk.Combobox(parent, values=MINUTES, width=4, state="readonly")
        cb_h.set(h)
        cb_m.set(m)
        cb_h.pack(side=tk.LEFT)
        ttk.Label(parent, text=":").pack(side=tk.LEFT, padx=1)
        cb_m.pack(side=tk.LEFT)
        return cb_h, cb_m

    def _init_schedule_tab(self):
        t = self.tab_schedule

        base_box = ttk.LabelFrame(t, text=" ⏰ 정규 근무시간 및 점심시간 (5분 단위) ", padding=8)
        base_box.pack(fill=tk.X, pady=(0, 8))

        r1 = ttk.Frame(base_box)
        r1.pack(fill=tk.X, pady=3)
        ttk.Label(r1, text="출근 ~ 퇴근:", width=13, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.sch_ws = self._make_hm_picker(r1, self.schedule_data.get("work_start", "08:30"))
        ttk.Label(r1, text="  ~  ").pack(side=tk.LEFT)
        self.sch_we = self._make_hm_picker(r1, self.schedule_data.get("work_end", "16:30"))

        r2 = ttk.Frame(base_box)
        r2.pack(fill=tk.X, pady=3)
        ttk.Label(r2, text="점심 시간:", width=13, font=("맑은 고딕", 9, "bold")).pack(side=tk.LEFT)
        self.sch_ls = self._make_hm_picker(r2, self.schedule_data.get("lunch_start", "12:20"))
        ttk.Label(r2, text="  ~  ").pack(side=tk.LEFT)
        self.sch_le = self._make_hm_picker(r2, self.schedule_data.get("lunch_end", "13:20"))

        per_box = ttk.LabelFrame(t, text=" 🔔 교시별 종료 시각 (조퇴 시작 기준) ", padding=8)
        per_box.pack(fill=tk.X, pady=(0, 8))

        self.sch_periods = {}
        periods = self.schedule_data.get("periods", {})
        grid_frame = ttk.Frame(per_box)
        grid_frame.pack(fill=tk.X)

        for idx, pkey in enumerate(PERIOD_KEYS):
            row_i = idx // 2
            col_i = idx % 2
            cell = ttk.Frame(grid_frame)
            cell.grid(row=row_i, column=col_i, sticky="w", padx=(0, 22), pady=3)
            ttk.Label(cell, text=f"{pkey}:", width=9).pack(side=tk.LEFT)
            self.sch_periods[pkey] = self._make_hm_picker(cell, periods.get(pkey, "15:10"))

        btn_row = ttk.Frame(t)
        btn_row.pack(fill=tk.X, pady=6)
        ttk.Button(btn_row, text="💾 일과표 저장 및 즉시 적용", command=self._save_schedule).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(btn_row, text="↩️ 기본값 복원", command=self._reset_schedule).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_row, text="📂 설정 폴더 열기", command=lambda: os.startfile(str(engine.DATA_DIR))).pack(side=tk.LEFT, padx=(4, 0))

        tip = tk.Label(
            t,
            text="※ 나이스는 5분 단위만 입력 가능하므로 교시 종료 시각을 5분 단위로 맞춰 저장해 주세요.\n"
                 "※ 동료 교사에게 배포 시 schedule.json 파일을 앱 폴더에 함께 두면 전 교사에게 자동 적용됩니다.",
            font=("맑은 고딕", 8),
            fg="#5D6D7E",
            justify="left",
        )
        tip.pack(anchor="w", pady=(4, 0))

    def _save_schedule(self):
        new_sch = {
            "work_start": f"{self.sch_ws[0].get()}:{self.sch_ws[1].get()}",
            "work_end": f"{self.sch_we[0].get()}:{self.sch_we[1].get()}",
            "lunch_start": f"{self.sch_ls[0].get()}:{self.sch_ls[1].get()}",
            "lunch_end": f"{self.sch_le[0].get()}:{self.sch_le[1].get()}",
            "periods": {k: f"{v[0].get()}:{v[1].get()}" for k, v in self.sch_periods.items()},
        }
        engine.save_schedule(new_sch)
        self.schedule_data = new_sch
        self._build_bokmu_schedule_buttons()
        self._build_overtime_buttons()
        self._refresh_header_info()
        self.log("✅ 일과표가 저장되어 복무 원클릭 버튼에 즉시 반영되었습니다.")
        messagebox.showinfo("저장 완료", "우리 학교 일과표가 저장 및 적용되었습니다.")

    def _reset_schedule(self):
        if not messagebox.askyesno("확인", "일과표를 기본값으로 복원하시겠습니까?"):
            return
        d = json.loads(json.dumps(engine.DEFAULT_SCHEDULE))
        self.sch_ws[0].set(d["work_start"].split(":")[0])
        self.sch_ws[1].set(d["work_start"].split(":")[1])
        self.sch_we[0].set(d["work_end"].split(":")[0])
        self.sch_we[1].set(d["work_end"].split(":")[1])
        self.sch_ls[0].set(d["lunch_start"].split(":")[0])
        self.sch_ls[1].set(d["lunch_start"].split(":")[1])
        self.sch_le[0].set(d["lunch_end"].split(":")[0])
        self.sch_le[1].set(d["lunch_end"].split(":")[1])
        for k, (ch, cm) in self.sch_periods.items():
            h, m = d["periods"][k].split(":")
            ch.set(h)
            cm.set(m)
        self._save_schedule()

    # ─────────────────────────────────────────────────────────────
    # [탭 4] 환경 및 인증서 설정 화면
    # ─────────────────────────────────────────────────────────────
    def _init_settings_tab(self):
        t = self.tab_settings

        # 1. 인증서 & 비밀번호
        sec_box = ttk.LabelFrame(t, text=" 🔐 교육행정 인증서 & Windows 자격 증명 ", padding=8)
        sec_box.pack(fill=tk.X, pady=(0, 8))

        row1 = ttk.Frame(sec_box)
        row1.pack(fill=tk.X, pady=2)
        ttk.Label(row1, text="인증서 선택:", width=12).pack(side=tk.LEFT)
        cands = list_gpki_certificates()
        current_cert = self.config_data.get("cert_name", "")
        self.cfg_cert_name = ttk.Combobox(row1, values=cands, width=18)
        if current_cert:
            self.cfg_cert_name.set(current_cert)
        elif cands:
            self.cfg_cert_name.set(cands[0])
        self.cfg_cert_name.pack(side=tk.LEFT, padx=(0, 6))
        self.cfg_cert_name.bind("<<ComboboxSelected>>", lambda _e: self._refresh_pw_status())

        row2 = ttk.Frame(sec_box)
        row2.pack(fill=tk.X, pady=2)
        ttk.Label(row2, text="인증서 암호:", width=12).pack(side=tk.LEFT)
        self.cfg_cert_pw = ttk.Entry(row2, show="*", width=18)
        self.cfg_cert_pw.pack(side=tk.LEFT, padx=(0, 6))

        self.pw_status_lbl = ttk.Label(row2, text="")
        self.pw_status_lbl.pack(side=tk.LEFT)
        self._refresh_pw_status()

        ttk.Button(sec_box, text="💾 비밀번호 Windows 자격 증명에 저장", command=self._save_password_to_keyring).pack(anchor="e", pady=(4, 0))

        # 2. 결재선 프리셋 매핑
        line_box = ttk.LabelFrame(t, text=" 📑 나이스 개인결재선 프리셋 이름 ", padding=8)
        line_box.pack(fill=tk.X, pady=(0, 8))

        l1 = ttk.Frame(line_box)
        l1.pack(fill=tk.X, pady=2)
        ttk.Label(l1, text="조퇴·외출:", width=11).pack(side=tk.LEFT)
        self.cfg_line_bokmu = ttk.Entry(l1, width=11)
        self.cfg_line_bokmu.insert(0, self.config_data.get("approval_line", "조퇴"))
        self.cfg_line_bokmu.pack(side=tk.LEFT, padx=(0, 8))

        ttk.Label(l1, text="연가·병가·공가:", width=13).pack(side=tk.LEFT)
        self.cfg_line_leave = ttk.Entry(l1, width=11)
        self.cfg_line_leave.insert(0, self.config_data.get("approval_line_leave", self.config_data.get("approval_line_special", "휴가")))
        self.cfg_line_leave.pack(side=tk.LEFT, padx=(0, 8))

        ttk.Label(l1, text="특별휴가:", width=9).pack(side=tk.LEFT)
        self.cfg_line_sp = ttk.Entry(l1, width=11)
        self.cfg_line_sp.insert(0, self.config_data.get("approval_line_special", "휴가"))
        self.cfg_line_sp.pack(side=tk.LEFT)

        l2 = ttk.Frame(line_box)
        l2.pack(fill=tk.X, pady=2)
        ttk.Label(l2, text="초과근무:", width=11).pack(side=tk.LEFT)
        self.cfg_line_ot = ttk.Entry(l2, width=11)
        self.cfg_line_ot.insert(0, self.config_data.get("approval_line_overtime", "조퇴"))
        self.cfg_line_ot.pack(side=tk.LEFT, padx=(0, 8))

        ttk.Label(l2, text="41조연수:", width=13).pack(side=tk.LEFT)
        self.cfg_line_41 = ttk.Entry(l2, width=11)
        self.cfg_line_41.insert(0, self.config_data.get("approval_line_41", "연구"))
        self.cfg_line_41.pack(side=tk.LEFT, padx=(0, 8))

        l3 = ttk.Frame(line_box)
        l3.pack(fill=tk.X, pady=2)
        ttk.Label(l3, text="관내출장:", width=11).pack(side=tk.LEFT)
        self.cfg_line_in = ttk.Entry(l3, width=11)
        self.cfg_line_in.insert(0, self.config_data.get("approval_line_in", "출장"))
        self.cfg_line_in.pack(side=tk.LEFT, padx=(0, 8))

        ttk.Label(l3, text="관외출장:", width=13).pack(side=tk.LEFT)
        self.cfg_line_out = ttk.Entry(l3, width=11)
        self.cfg_line_out.insert(0, self.config_data.get("approval_line_out", "출장"))
        self.cfg_line_out.pack(side=tk.LEFT)

        # 3. 교육청 / 연락처
        info_box = ttk.LabelFrame(t, text=" 🏫 교육청 · 연락처 ", padding=8)
        info_box.pack(fill=tk.X, pady=(0, 8))

        i0 = ttk.Frame(info_box)
        i0.pack(fill=tk.X, pady=2)
        ttk.Label(i0, text="시도교육청:", width=12).pack(side=tk.LEFT)
        self.cfg_office = ttk.Combobox(i0, values=list(engine.OFFICE_NEIS_URLS.keys()), width=20, state="readonly")
        self.cfg_office.set(find_office_by_url(self.config_data.get("neis_url", "")))
        self.cfg_office.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(i0, text="연락처:", width=7).pack(side=tk.LEFT)
        self.cfg_contact = ttk.Entry(i0, width=16)
        self.cfg_contact.insert(0, self.config_data.get("contact", ""))
        self.cfg_contact.pack(side=tk.LEFT)

        b_row = ttk.Frame(t)
        b_row.pack(fill=tk.X, pady=4)
        ttk.Button(b_row, text="💾 설정 전체 저장", command=self._save_all_settings).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(b_row, text="📸 증빙 캡처 폴더", command=lambda: os.startfile(str(engine.SCREENSHOT_DIR))).pack(side=tk.LEFT, padx=(4, 0))

        notice = tk.Label(
            t,
            text="⚠️ [필독] 1. 나이스 개인결재선에서 마지막 결재자는 반드시 '결재'(검토 X)로 지정되어야 합니다.\n"
                 "         2. 학교 밖(가정 등)에서는 EVPN 로그인 후 실행하세요. (Chrome·Edge·웨일 등 Chromium 브라우저 자동 지원)",
            font=("맑은 고딕", 8),
            fg="#C0392B",
            justify="left",
        )
        notice.pack(anchor="w", pady=(4, 0))

    def _refresh_pw_status(self):
        cert = self.cfg_cert_name.get().strip()
        saved_pw = keyring.get_password(engine.KEYRING_SERVICE, cert) if cert else None
        if saved_pw:
            self.pw_status_lbl.config(text="● 암호 저장됨", foreground="#27AE60")
        else:
            self.pw_status_lbl.config(text="○ 암호 미저장", foreground="#E74C3C")

    def _save_password_to_keyring(self):
        cert = self.cfg_cert_name.get().strip()
        pw = self.cfg_cert_pw.get().strip()
        if not cert:
            messagebox.showwarning("경고", "인증서를 선택하거나 이름을 입력해 주세요.")
            return
        if not pw:
            messagebox.showwarning("경고", "비밀번호를 입력해 주세요.")
            return
        try:
            keyring.set_password(engine.KEYRING_SERVICE, cert, pw)
            self.cfg_cert_pw.delete(0, tk.END)
            self._refresh_pw_status()
            # 인증서 이름도 함께 설정에 반영
            self.config_data["cert_name"] = cert
            engine.save_config_safe({"cert_name": cert})
            self._refresh_header_info()
            messagebox.showinfo("성공", f"인증서 '{cert}'의 비밀번호가 Windows 자격 증명 관리자에 안전하게 저장되었습니다.")
        except Exception as e:
            messagebox.showerror("오류", f"비밀번호 저장 실패: {e}")

    def _save_all_settings(self):
        office = self.cfg_office.get()
        updates = {
            "neis_url": engine.OFFICE_NEIS_URLS.get(office, engine.DEFAULT_CONFIG["neis_url"]),
            "cert_name": self.cfg_cert_name.get().strip(),
            "contact": self.cfg_contact.get().strip(),
            "approval_line": self.cfg_line_bokmu.get().strip(),
            "approval_line_leave": self.cfg_line_leave.get().strip(),
            "approval_line_special": self.cfg_line_sp.get().strip(),
            "approval_line_overtime": self.cfg_line_ot.get().strip(),
            "approval_line_41": self.cfg_line_41.get().strip(),
            "approval_line_in": self.cfg_line_in.get().strip(),
            "approval_line_out": self.cfg_line_out.get().strip(),
        }
        engine.save_config_safe(updates)
        self.config_data.update(updates)
        self._on_bokmu_kind_change()
        self.sp_line.set(updates["approval_line_special"] or "휴가")
        self.ot_line.set(updates["approval_line_overtime"] or "조퇴")
        self.f41_line.set(updates["approval_line_41"] or "연구")
        self._on_chuljang_kind_change()
        self._refresh_header_info()
        self._refresh_pw_status()
        messagebox.showinfo("성공", "설정이 저장되었습니다.")

    # ─────────────────────────────────────────────────────────────
    # [탭 8] 도움말 (사용법 · 결재선 등록 · 보안 안내)
    # ─────────────────────────────────────────────────────────────
    def _init_help_tab(self):
        t = self.tab_help

        box = ttk.Frame(t)
        box.pack(fill=tk.BOTH, expand=True)

        scroll = ttk.Scrollbar(box, orient=tk.VERTICAL)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        txt = tk.Text(
            box,
            height=19,
            wrap=tk.WORD,
            font=("맑은 고딕", 9),
            bg="#FAFAFA",
            fg="#222222",
            relief=tk.SOLID,
            bd=1,
            padx=12,
            pady=10,
            yscrollcommand=scroll.set,
        )
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.config(command=txt.yview)

        txt.tag_configure("h1", font=("맑은 고딕", 10, "bold"), foreground="#1B4F72", spacing1=8, spacing3=3)
        txt.tag_configure("bold", font=("맑은 고딕", 9, "bold"), foreground="#111111")
        txt.tag_configure("warn", font=("맑은 고딕", 9, "bold"), foreground="#B03A2E")
        txt.tag_configure("muted", font=("맑은 고딕", 8), foreground="#566573")

        sections = [
            ("1. 최초 1회 준비사항", [
                ("• ", "normal"), ("Chromium 기반 브라우저", "bold"), (" (Chrome·Edge·웨일·Brave 등 자동 감지) 및 ", "normal"), ("C:\\GPKI", "bold"), (" 인증서 준비\n", "normal"),
                ("• ", "normal"), ("[⚙️ 설정] 탭", "bold"), ("에서 시도교육청, 연락처, 인증서 성명, 인증서 비밀번호 저장\n", "normal"),
                ("• ", "normal"), ("[🕒 일과표] 탭", "bold"), ("에서 출퇴근·교시 종료 시각 저장 → 복무 원클릭 버튼에 자동 반영\n", "normal"),
            ]),
            ("2. 나이스 개인결재선 등록 방법 (필수)", [
                ("① 나이스 접속 → ", "normal"), ("[복무] → [개인근무상황관리]", "bold"), ("(또는 개인출장관리) → [신청] 클릭\n", "normal"),
                ("② 신청 창에서 ", "normal"), ("[결재선 지정] → [개인결재선 관리]", "bold"), (" 메뉴 진입\n", "normal"),
                ("③ 자주 쓰는 결재선을 이름 붙여 저장 (예: ", "normal"), ("조퇴, 휴가, 연구, 출장", "bold"), (")\n", "normal"),
                ("   ※ 주의: ", "warn"), ("최종 결재자(교감·교장 등)의 결재 유형이 반드시 ‘결재’로 지정되어 있어야 합니다.\n", "normal"),
                ("④ 저장한 결재선 이름을 이 앱의 ", "normal"), ("[⚙️ 설정] 탭 결재선 칸", "bold"), ("에 똑같이 입력 후 저장\n", "normal"),
            ]),
            ("3. 인증서 암호·개인정보 안전성 (Windows 자격 증명)", [
                ("• 인증서 비밀번호는 ", "normal"), ("파일이나 .exe 안에 평문으로 저장되지 않습니다.\n", "bold"),
                ("• Windows 기본 보안 저장소인 ", "normal"), ("Windows 자격 증명 관리자(DPAPI 암호화)", "bold"), ("에만 보관됩니다.\n", "normal"),
                ("• 설정·일과표·증빙 캡처는 내 PC의 ", "normal"), ("%LOCALAPPDATA%\\neis-automation\\", "bold"), (" 폴더에만 저장되며 외부로 전송되지 않습니다.\n", "normal"),
                ("• .exe 파일 자체에는 개인정보가 전혀 남지 않아 동료 교사에게 그대로 복사·배포해도 안전합니다.\n", "normal"),
            ]),
            ("4. 주요 사용 팁", [
                ("• ", "normal"), ("🧪 연습 (미상신)", "bold"), (": 처음 사용 시 먼저 눌러 폼 입력과 증빙 캡처가 정확한지 안전하게 확인하세요.\n", "normal"),
                ("• ", "normal"), ("동반 출장자 일괄 상신", "bold"), (": [🚗 출장] 탭의 ‘동반 출장자’ 칸에 성명을 쉼표로 입력(예: 홍길동, 김영희)하면 자동 검색·추가 후 동일시간설정까지 한 번에 처리됩니다.\n", "normal"),
                ("• ", "normal"), ("증빙 자동 저장", "bold"), (": 상신 직전 나이스 화면이 screenshots 폴더에 PNG로 자동 기록됩니다.\n", "normal"),
            ]),
            ("5. 문제 해결 (FAQ)", [
                ("• 최초 실행 시 Windows 보안 경고(SmartScreen): ", "bold"), ("[추가 정보] → [실행] 클릭\n", "normal"),
                ("• 결재선 선택 실패 시: ", "bold"), ("나이스에 저장된 개인결재선 이름과 [⚙️ 설정] 탭 이름이 띄어쓰기까지 일치하는지 확인\n", "normal"),
            ]),
            ("6. 오픈소스 라이선스 및 출처 (MIT License)", [
                ("• 본 프로그램은 ", "normal"), ("neis-automation-kit (MIT License)", "bold"), ("의 나이스 인증서 로그인·공지 팝업 처리 패턴을 참고하여 독립 데스크톱 앱으로 재구성했습니다.\n", "normal"),
                ("• Copyright (c) 2026 간편복무(neis-quick-pass) contributors / Based on work Copyright (c) 2026 neis-automation-kit contributors\n", "muted"),
                ("• Permission is hereby granted, free of charge, to any person obtaining a copy of this software, to deal in the Software without restriction under the MIT License, subject to including this copyright and permission notice. THE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND.\n", "muted"),
            ]),
        ]

        for title, items in sections:
            txt.insert(tk.END, f"{title}\n", "h1")
            for text_part, tag in items:
                if tag == "normal":
                    txt.insert(tk.END, text_part)
                else:
                    txt.insert(tk.END, text_part, tag)

        txt.config(state=tk.DISABLED)

        btn_row = ttk.Frame(t)
        btn_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(
            btn_row,
            text="🔐 Windows 자격 증명 관리자 열기",
            command=self._open_credential_manager,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(
            btn_row,
            text="📂 개인 데이터·증빙 폴더 열기",
            command=self._open_data_dir,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))

    def _open_credential_manager(self):
        try:
            subprocess.Popen(["control", "/name", "Microsoft.CredentialManager"])
        except Exception as e:
            messagebox.showerror("오류", f"자격 증명 관리자를 열 수 없습니다: {e}")

    def _open_data_dir(self):
        try:
            os.startfile(str(engine.DATA_DIR))
        except Exception as e:
            messagebox.showerror("오류", f"폴더를 열 수 없습니다: {e}")

    # ─────────────────────────────────────────────────────────────
    # 상태 패널 및 실행 엔진 연동 (직관적 5단계 + % 진행률)
    # ─────────────────────────────────────────────────────────────
    def _build_status_panel(self):
        panel = ttk.LabelFrame(self, text=" 진행 상황 및 로그 ", padding=8)
        panel.pack(fill=tk.BOTH, expand=True, padx=10, pady=(2, 8))

        # 5단계 시각적 스텝 표시기
        step_frame = ttk.Frame(panel)
        step_frame.pack(fill=tk.X, pady=(0, 6))
        self.step_names = ["① 로그인", "② 메뉴이동", "③ 폼 작성", "④ 결재선", "⑤ 상신완료"]
        self.step_labels = []
        for idx, name in enumerate(self.step_names):
            lbl = tk.Label(
                step_frame,
                text=name,
                font=("맑은 고딕", 8, "bold"),
                bg="#ECEFF1",
                fg="#7F8C8D",
                padx=6,
                pady=3,
                relief="flat",
            )
            lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
            self.step_labels.append(lbl)

        # 현재 상태 텍스트 + 굵은 퍼센트 숫자
        top_row = ttk.Frame(panel)
        top_row.pack(fill=tk.X, pady=(0, 4))
        self.status_lbl = ttk.Label(top_row, text="대기 중 (항목을 선택하고 상신을 누르세요)", font=("맑은 고딕", 9, "bold"))
        self.status_lbl.pack(side=tk.LEFT, anchor="w")
        self.pct_lbl = tk.Label(top_row, text="0%", font=("맑은 고딕", 11, "bold"), fg="#2980B9")
        self.pct_lbl.pack(side=tk.RIGHT)

        self.progress = ttk.Progressbar(
            panel,
            mode="determinate",
            maximum=100,
            value=0,
            style="Custom.Horizontal.TProgressbar",
        )
        self.progress.pack(fill=tk.X, pady=(0, 6))

        self.log_txt = tk.Text(panel, height=5, font=("Consolas", 9), bg="#F8F9F9", relief="flat")
        self.log_txt.pack(fill=tk.BOTH, expand=True)

    def _update_step_badges(self, current_step: int, is_error: bool = False):
        """current_step: -1(대기), 0~4(진행 중), 5(전체 완료)"""
        for idx, lbl in enumerate(self.step_labels):
            base = self.step_names[idx]
            if current_step < 0:
                lbl.config(text=base, bg="#ECEFF1", fg="#7F8C8D")
            elif idx < current_step:
                lbl.config(text=f"✔ {base[2:]}", bg="#D4EFDF", fg="#196F3D")
            elif idx == current_step:
                if is_error:
                    lbl.config(text=f"✕ {base[2:]}", bg="#FADBD8", fg="#922B21")
                else:
                    lbl.config(text=f"▶ {base[2:]}", bg="#D6EAF8", fg="#1B4F72")
            else:
                lbl.config(text=base, bg="#ECEFF1", fg="#95A5A6")

    def set_progress(self, pct: int, step_idx: int, label: str):
        self.after(0, self._apply_progress, pct, step_idx, label)

    def _apply_progress(self, pct: int, step_idx: int, label: str):
        self.progress["value"] = pct
        self.pct_lbl.config(text=f"{pct}%")
        self.status_lbl.config(text=label)
        self._current_step_idx = step_idx
        if pct >= 100:
            self.progress.config(style="Done.Horizontal.TProgressbar")
            self.pct_lbl.config(fg="#27AE60")
        else:
            self.progress.config(style="Custom.Horizontal.TProgressbar")
            self.pct_lbl.config(fg="#2980B9")
        self._update_step_badges(step_idx)

    def log(self, msg):
        self.after(0, self._append_log, msg)

    def _append_log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_txt.insert(tk.END, f"[{ts}] {msg}\n")
        self.log_txt.see(tk.END)

    def _start_action(self, task_type, dry_run=False):
        if self.is_running:
            messagebox.showwarning("알림", "이미 작업이 진행 중입니다.")
            return

        if task_type == "복무":
            s_d = self.bokmu_date.get().strip()
            e_d = self.bokmu_end_date.get().strip() or s_d
            params = {
                "kind": self.bokmu_kind.get(),
                "date": s_d,
                "start_date": s_d,
                "end_date": e_d,
                "start_hm": f"{self.bokmu_sh.get()}:{self.bokmu_sm.get()}",
                "end_hm": f"{self.bokmu_eh.get()}:{self.bokmu_em.get()}",
                "reason": self.bokmu_reason.get(),
                "approval_line": self.bokmu_line.get(),
                "dry_run": dry_run,
            }
        elif task_type == "특별휴가":
            params = {
                "kind": self.sp_kind.get(),
                "start_date": self.sp_start_date.get().strip(),
                "end_date": self.sp_end_date.get().strip(),
                "start_hm": f"{self.sp_sh.get()}:{self.sp_sm.get()}",
                "end_hm": f"{self.sp_eh.get()}:{self.sp_em.get()}",
                "reason": self.sp_reason.get(),
                "child": self.sp_child.get().strip(),
                "over8": self.sp_over8.get(),
                "approval_line": self.sp_line.get(),
                "dry_run": dry_run,
            }
        elif task_type == "초과근무":
            params = {
                "kind": self.ot_kind.get(),
                "date": self.ot_date.get(),
                "start_hm": f"{self.ot_sh.get()}:{self.ot_sm.get()}",
                "end_hm": f"{self.ot_eh.get()}:{self.ot_em.get()}",
                "reason": self.ot_reason.get(),
                "approval_line": self.ot_line.get(),
                "dry_run": dry_run,
            }
        elif task_type == "41조연수":
            params = {
                "start_date": self.f41_start_date.get().strip(),
                "end_date": self.f41_end_date.get().strip(),
                "place": self.f41_place.get(),
                "reason": self.f41_reason.get(),
                "approval_line": self.f41_line.get(),
                "dry_run": dry_run,
            }
            if not params["place"].strip():
                messagebox.showwarning("경고", "목적지를 입력해 주세요.")
                return
        else:
            raw_comp = self.chuljang_companions.get().strip()
            companions = [x.strip() for x in raw_comp.replace(";", ",").split(",") if x.strip()] if raw_comp else []
            params = {
                "kind": self.chuljang_kind.get(),
                "no_travel_fee": (self.chuljang_travel_fee.get() == "부지급"),
                "gov_car": bool(self.chuljang_gov_car.get()),
                "start_date": self.chuljang_start_date.get().strip(),
                "end_date": self.chuljang_end_date.get().strip(),
                "start_hm": f"{self.chuljang_sh.get()}:{self.chuljang_sm.get()}",
                "end_hm": f"{self.chuljang_eh.get()}:{self.chuljang_em.get()}",
                "place": self.chuljang_place.get(),
                "reason": self.chuljang_reason.get(),
                "companions": companions,
                "approval_line": self.chuljang_line.get(),
                "dry_run": dry_run,
            }
            if not params["place"].strip():
                messagebox.showwarning("경고", "출장지를 입력해 주세요.")
                return

        if not params["reason"].strip():
            messagebox.showwarning("경고", "사유(또는 출장 목적)를 입력해 주세요.")
            return

        self.is_running = True
        self._current_step_idx = 0
        self._apply_progress(2, 0, f"{task_type} 상신 준비 중...")
        self.log(f"▶ {task_type} 상신 작업 시작... (모드: {'연습' if dry_run else '실제 상신'})")

        threading.Thread(target=self._worker_thread, args=(task_type, params), daemon=True).start()

    def _worker_thread(self, task_type, params):
        try:
            ok, shot_path = engine.submit_sync(task_type, params, log_cb=self.log, progress_cb=self.set_progress)
            new_hist = engine.record_submission_history(task_type, params)
            self.after(0, self._on_success, task_type, params["dry_run"], shot_path, new_hist)
        except Exception as e:
            self.after(0, self._on_failure, str(e))
        finally:
            self.after(0, self._on_finished)

    def _on_success(self, task_type, dry_run, shot_path, new_hist=None):
        if new_hist is not None:
            self.history_data = new_hist
            self._refresh_all_phrase_combos()
        self._apply_progress(100, 5, f"{task_type} {'연습 검증' if dry_run else '결재 상신'} 완료!")
        mode_str = "연습 검증" if dry_run else "결재 상신"
        msg = f"{task_type} {mode_str}이(가) 완료되었습니다!\n\n증빙 사진: {Path(shot_path).name}"
        if messagebox.askyesno("완료", f"{msg}\n\n화면 캡처 이미지를 확인하시겠습니까?"):
            os.system(f'explorer.exe /select,"{shot_path}"')

    def _on_failure(self, err_msg):
        step = getattr(self, "_current_step_idx", 0)
        self.progress.config(style="Err.Horizontal.TProgressbar")
        self.pct_lbl.config(fg="#E74C3C")
        self.status_lbl.config(text="❌ 오류로 중단되었습니다")
        self._update_step_badges(step, is_error=True)
        messagebox.showerror("오류", f"작업 중 오류가 발생했습니다:\n\n{err_msg}")

    def _on_finished(self):
        self.is_running = False


if __name__ == "__main__":
    app = QuickBokmuApp()
    app.mainloop()
