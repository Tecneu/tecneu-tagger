<#
  build-prod.ps1 — Genera el INSTALADOR de producción del Tecneu Tagger en UN paso.

  Hace todo automático (sin abrir la UI de Inno Setup):
    1) Valida env/.env.production (PROVISION_KEY de prod + API_BASE_URL).
    2) PyInstaller: encripta .env.production -> .env.production.enc y arma dist/main.exe.
    3) Inno Setup (ISCC): arma el instalador protegido por contraseña -> Output/TTaggerSetup.exe.

  Uso:
    powershell -ExecutionPolicy Bypass -File build-prod.ps1

  Requisito (una sola vez): haber corrido `pipenv install` (ver README).
  El script resuelve el entorno virtual solo, no necesita pipenv en el PATH.
#>
$ErrorActionPreference = 'Stop'
$proj = $PSScriptRoot
Set-Location $proj

function Fail($msg) { Write-Host "`n[ERROR] $msg" -ForegroundColor Red; exit 1 }

Write-Host "==== Build PRODUCCION - Tecneu Tagger ====" -ForegroundColor Cyan

# ---- 1) Validar env/.env.production ----
$envProd = Join-Path $proj 'env\.env.production'
if (-not (Test-Path $envProd)) { Fail "No existe env/.env.production. Debe tener PROVISION_KEY y API_BASE_URL." }
$envText = Get-Content $envProd -Raw
if ($envText -match 'PEGA_AQUI|__PEGA') { Fail "env/.env.production aun tiene el placeholder. Pega la provisioning key REAL de produccion." }
if ($envText -notmatch '(?m)^\s*PROVISION_KEY\s*=\s*tcn_pk_') { Fail "env/.env.production no tiene una PROVISION_KEY valida (tcn_pk_...)." }
Write-Host "[1/3] env/.env.production OK." -ForegroundColor Green

# ---- 2) Resolver el python del entorno virtual (sin depender del PATH) ----
$venvPy = $null
try {
  $vp = (& pipenv --venv 2>$null)
  if ($LASTEXITCODE -eq 0 -and $vp) {
    $cand = Join-Path ($vp.Trim()) 'Scripts\python.exe'
    if (Test-Path $cand) { $venvPy = $cand }
  }
} catch {}
if (-not $venvPy) {
  $vdir = Get-ChildItem "$env:USERPROFILE\.virtualenvs" -Directory -Filter 'TecneuTagger*' -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($vdir) {
    $cand = Join-Path $vdir.FullName 'Scripts\python.exe'
    if (Test-Path $cand) { $venvPy = $cand }
  }
}
if (-not $venvPy) { Fail "No encontre el entorno virtual. Corre 'pipenv install' primero (reabre la terminal para tener pipenv en PATH)." }
Write-Host "      venv python: $venvPy" -ForegroundColor DarkGray

# ---- 3) PyInstaller (encripta env + arma dist/main.exe) ----
Write-Host "[2/3] PyInstaller (encripta .env.production y arma main.exe)... (puede tardar)" -ForegroundColor Cyan
& $venvPy -m PyInstaller --noconfirm main.spec
if ($LASTEXITCODE -ne 0) { Fail "PyInstaller fallo." }
$exe = Join-Path $proj 'dist\main.exe'
if (-not (Test-Path $exe)) { Fail "PyInstaller no genero dist/main.exe." }
Write-Host "      dist/main.exe generado." -ForegroundColor Green

# ---- 4) Inno Setup (instalador protegido por contrasena) ----
Write-Host "[3/3] Inno Setup (instalador protegido)..." -ForegroundColor Cyan
$iscc = @(
  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
  "${env:ProgramFiles}\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { Fail "No encontre ISCC.exe (Inno Setup 6). Instalalo: https://jrsoftware.org/isdl.php" }
& $iscc 'InnoSetup.iss'
if ($LASTEXITCODE -ne 0) { Fail "Inno Setup (ISCC) fallo." }

$installer = Join-Path $proj 'Output\TTaggerSetup.exe'
Write-Host "`n[OK] LISTO. Instalador de produccion:" -ForegroundColor Green
Write-Host "     $installer"
Write-Host "     (protegido con contrasena de instalacion; el .exe trae la PROVISION_KEY de prod encriptada)"
