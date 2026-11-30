<#
Memasang Sidewalk Sentinel supaya jalan sendiri di laptop ini setiap kali Anda masuk ke akun Windows,
dan menjaga laptop tidak tidur saat tersambung ke pengisi daya.

Pasang  : powershell -ExecutionPolicy Bypass -File tools\pasang_24jam.ps1
Pasang dan langsung jalankan : tambahkan -Mulai
Lepas   : powershell -ExecutionPolicy Bypass -File tools\pasang_24jam.ps1 -Hapus
Tanpa mengubah pengaturan daya : tambahkan -LewatiDaya

Yang dibuat: satu tugas di Penjadwal Tugas Windows bernama SidewalkSentinel yang menjalankan
"python main.py --tetap --jaga" di folder proyek ini. Penjaga di dalamnya memulai server lagi bila berhenti.
Keluaran server ada di data\log\server.log.

Berkas ini sengaja hanya berisi huruf ASCII: PowerShell lama membaca berkas tanpa BOM sebagai ANSI.
#>
param(
    [switch]$Hapus,
    [switch]$Mulai,
    [switch]$LewatiDaya,
    [string]$Python = "",
    [string]$NamaTugas = "SidewalkSentinel"
)

$ErrorActionPreference = "Stop"
$proyek = Split-Path -Parent $PSScriptRoot

if ($Hapus) {
    Stop-ScheduledTask -TaskName $NamaTugas -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $NamaTugas -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Tugas $NamaTugas dilepas. Server yang sedang berjalan (bila ada) dihentikan."
    Write-Host "Pengaturan daya tidak dikembalikan otomatis: ubah lewat Settings > System > Power."
    exit 0
}

# 1. Python yang dipakai: yang sedang aktif di terminal ini, kecuali diberikan lewat -Python.
if ($Python -eq "") {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Python tidak ditemukan. Jalankan skrip ini dari terminal tempat 'python main.py' biasa berjalan." }
    $Python = $cmd.Source
}
if (-not (Test-Path $Python)) { throw "Python tidak ada di $Python" }
$pythonw = Join-Path (Split-Path $Python) "pythonw.exe"      # tanpa jendela konsol yang menggantung di layar
$jalankan = if (Test-Path $pythonw) { $pythonw } else { $Python }

& $Python -c "import ultralytics, cv2, numpy"
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Paket Python belum lengkap untuk $Python. Pasang dulu: pip install -r requirements.txt"
}

# 2. Tailscale: dicari seperti yang dilakukan server (PATH, lalu folder pemasangan bawaan).
$tailscale = Get-Command tailscale -ErrorAction SilentlyContinue
if (-not $tailscale -and -not (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe")) {
    Write-Warning "Tailscale belum terpasang. Pasang: winget install --id Tailscale.Tailscale (lalu masuk dengan akun Anda)."
}

# 3. Tugas terjadwal: mulai saat masuk akun, jalan di baterai juga, tanpa batas waktu, dan diulang bila gagal.
$aksi = New-ScheduledTaskAction -Execute $jalankan -Argument "main.py --tetap --jaga" -WorkingDirectory $proyek
$akun = "$env:USERDOMAIN\$env:USERNAME"
$pemicu = New-ScheduledTaskTrigger -AtLogOn -User $akun
$setelan = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 1)
$prinsip = New-ScheduledTaskPrincipal -UserId $akun -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $NamaTugas -Action $aksi -Trigger $pemicu -Settings $setelan -Principal $prinsip -Force | Out-Null
Write-Host "Tugas $NamaTugas terpasang: berjalan setiap Anda masuk ke akun Windows."

# 4. Daya: tidak tidur dan tidak hibernasi saat di pengisi daya; menutup layar laptop tidak menidurkannya.
if (-not $LewatiDaya) {
    powercfg /change standby-timeout-ac 0
    powercfg /change hibernate-timeout-ac 0
    powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
    powercfg /setactive SCHEME_CURRENT
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Pengaturan daya tidak berubah. Coba jalankan PowerShell sebagai Administrator, atau ubah lewat Settings > System > Power."
    } else {
        Write-Host "Daya: saat tersambung ke pengisi daya laptop tidak tidur, dan menutup layar tidak menidurkannya."
    }
}

if ($Mulai) {
    Start-ScheduledTask -TaskName $NamaTugas
    Write-Host "Server dijalankan. Tunggu sekitar satu menit, lalu buka http://localhost:8000/hp"
} else {
    Write-Host "Belum dijalankan. Hentikan server yang sedang jalan di terminal (Ctrl+C), lalu:"
    Write-Host "  Start-ScheduledTask -TaskName $NamaTugas"
}
Write-Host "Lihat keluaran server: $proyek\data\log\server.log"
