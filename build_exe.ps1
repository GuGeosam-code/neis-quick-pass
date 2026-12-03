# -*- coding: utf-8 -*-
# 나이스 간편 복무·출장 상신 단일 실행 파일(.exe, --onefile) 빌드 스크립트
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    $Fallback = Join-Path (Split-Path -Parent $Root) "neis-automation-kit\.venv\Scripts\python.exe"
    if (Test-Path $Fallback) {
        $Py = $Fallback
    } else {
        throw "가상환경(.venv)을 찾을 수 없습니다: $Py"
    }
}

$AppName = "나이스간편복무출장"
$DistRoot = Join-Path $Root "dist"
$ExePath = Join-Path $DistRoot "$AppName.exe"
$IconPath = Join-Path $Root "app_icon.ico"

if (-not (Test-Path $IconPath)) {
    throw "아이콘 파일을 찾을 수 없습니다: $IconPath"
}

Write-Host "[1/3] 단일 실행 파일(.exe, --onefile + 아이콘) 빌드 중..." -ForegroundColor Cyan
& $Py -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onefile `
    --name $AppName `
    --icon $IconPath `
    --add-data "$IconPath;." `
    --collect-all playwright `
    --hidden-import keyring.backends.Windows `
    --hidden-import win32timezone `
    QuickBokmu.pyw

if (-not (Test-Path $ExePath)) {
    throw "빌드 산출물($ExePath) 생성에 실패했습니다."
}

Write-Host "[2/3] 빌드 중간 아티팩트 자동 정리 중..." -ForegroundColor Cyan
foreach ($t in @((Join-Path $Root "build"), (Join-Path $Root "$AppName.spec"))) {
    if (Test-Path $t) {
        Remove-Item $t -Recurse -Force
    }
}

Write-Host "[3/3] 빌드 완료!" -ForegroundColor Green
Write-Host " - 단일 실행 파일: $ExePath"
