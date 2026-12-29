# 간편복무 (NEIS Quick Pass)

교원의 나이스(NEIS) 반복 복무·출장 상신 업무를 **백그라운드(브라우저 창 숨김) 원클릭**으로 처리하는 Windows 데스크톱 앱입니다.

## 다운로드 (Windows)
* **바로 다운로드 (`v1.0.3`, 최신)**: [GanpyeonBokmu_v1.0.3.exe](https://github.com/GuGeosam-code/neis-quick-pass/releases/download/v1.0.3/GanpyeonBokmu_v1.0.3.exe)
* **릴리즈 페이지 (설치·사용 안내 포함)**: [v1.0.3 Release Notes](https://github.com/GuGeosam-code/neis-quick-pass/releases/tag/v1.0.3)
* 최초 실행 시 Windows SmartScreen 경고가 나타나면 **[추가 정보] → [실행]**을 눌러 실행하세요.

## 주요 기능
* **📋 복무 신청**: 조퇴·외출·지각·병조퇴·병외출·병지각(`조퇴` 결재선) + 종일/다일 **연가·병가·공가**(`휴가` 결재선 자동 전환, 우리 학교 일과표 기반 교시별 원클릭 프리셋 지원)
* **⏰ 초과근무**: 시간외 근무·휴일 근무 (퇴근 시각 기준 1~5시간 빠른 선택, 기본 결재선 `조퇴`)
* **📚 41조연수**: 교육공무원법 제41조 연수 기간·목적지·사유 입력 (기본 결재선 `연구`)
* **🚗 출장 신청**: 관내·관외 출장 (**여비지급/여비부지급·공용차량 이용** 선택, 단시간 출장 0일 자동 보정, 동반 출장자 일괄 추가·동일시간설정 지원)
* **🎁 특별휴가**: 가족돌봄휴가(유급/무급)·경조사휴가·학습휴가·장기재직휴가 등 (기본 결재선 `휴가`)
* **🕒 일과표 설정**: 학교별 출근·퇴근·점심 및 1~7교시 종료 시각을 5분 단위로 설정·저장 (`%LOCALAPPDATA%\neis-automation\schedule.json`)
* **📊 직관적 진행률 UI**: 5단계 스텝 표시기(`로그인 → 메뉴이동 → 폼 작성 → 결재선 → 상신완료`) + 실시간 퍼센트(%) 게이지
* **❓ 도움말 탭**: 나이스 개인결재선 등록 방법, Windows 자격 증명 안전성, 주요 사용 팁 및 바로가기 버튼 내장
* **🔒 개인정보 및 보안 격리**: 인증서 암호는 Windows 자격 증명 관리자(`keyring`)에 저장, 설정·프로필·증빙 캡처는 각 PC의 `%LOCALAPPDATA%\neis-automation\`에 저장

## 사전 준비 (사용자 PC)
1. **Chromium 기반 브라우저** (Chrome, Microsoft Edge, 네이버 웨일, Brave 등 자동 탐지 — Windows 기본 Edge 바로 지원)
2. **GPKI 인증서** (`C:\GPKI\Certificate\class2`) 보유
3. 나이스(NEIS)에 본인 **개인결재선 프리셋**(예: `조퇴`, `연구`, `출장`) 사전 등록
   * ⚠️ 개인결재선의 **최종 결재자는 반드시 `결재`**(검토 X)로 지정되어 있어야 합니다.

## 개발 환경 실행 및 단일 `.exe` 빌드
```powershell
# 1. 가상환경 생성 및 패키지 설치
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# 2. 소스 직접 실행
.\.venv\Scripts\pythonw.exe QuickBokmu.pyw

# 3. 단일 실행 파일(.exe, --onefile) 빌드
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
# -> dist\간편복무.exe 생성
```

## Credits & License
* 본 프로젝트는 [neis-automation-kit](https://github.com/workcalmkite-hue/neis-automation-kit) (MIT License)의 나이스 인증서 로그인 및 공지 팝업 처리 패턴을 참고하여 독립 데스크톱 앱으로 재구성했습니다.
* 라이선스: [MIT License](LICENSE)
