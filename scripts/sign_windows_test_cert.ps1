# Makes a self-signed code-signing certificate for internal test builds of the
# Windows installer, and prints the electron-builder signing variables.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/sign_windows_test_cert.ps1
#   -> sets nothing in the caller; use the "Export for the build" block below
#      or pass -GithubEnv to append CSC_LINK and CSC_KEY_PASSWORD to $env:GITHUB_ENV.
#
#   -Trust    also puts the certificate in the "Trusted Root Certification
#             Authorities" store of the current user, because Windows reports a
#             signature as Valid only when the chain is trusted. The update
#             signature check needs that.
#   To delete the test certificate later, open certmgr.msc and remove
#   "Gomrok Test Signing" from Personal and from Trusted Root Certification
#   Authorities. Windows does not let a script delete a root certificate.
#
# A self-signed certificate is for internal testing only. Public downloads need
# a certificate from a real certificate authority.
param(
  [string]$OutDir = (Join-Path $env:TEMP "gomrok-test-cert"),
  [string]$Subject = "CN=Gomrok Test Signing",
  [string]$Password = "gomrok-test-cert",
  [switch]$Trust,
  [switch]$GithubEnv
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Path $OutDir | Out-Null }

$cert = Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert -ErrorAction SilentlyContinue |
  Where-Object { $_.Subject -eq $Subject } | Sort-Object NotAfter -Descending | Select-Object -First 1

if (-not $cert) {
  Write-Output "Creating a self-signed code-signing certificate: $Subject"
  $cert = New-SelfSignedCertificate `
    -Type CodeSigningCert `
    -Subject $Subject `
    -KeyUsage DigitalSignature `
    -KeyExportPolicy Exportable `
    -KeyAlgorithm RSA -KeyLength 3072 `
    -CertStoreLocation Cert:\CurrentUser\My `
    -NotAfter (Get-Date).AddYears(2)
} else {
  Write-Output "Using the existing test certificate: $($cert.Thumbprint)"
}

$pfxPath = Join-Path $OutDir "gomrok-test-signing.pfx"
$cerPath = Join-Path $OutDir "gomrok-test-signing.cer"
$secure = ConvertTo-SecureString -String $Password -Force -AsPlainText
Export-PfxCertificate -Cert $cert -FilePath $pfxPath -Password $secure | Out-Null
Export-Certificate -Cert $cert -FilePath $cerPath | Out-Null

$inRoot = Get-ChildItem Cert:\CurrentUser\Root -ErrorAction SilentlyContinue |
  Where-Object { $_.Thumbprint -eq $cert.Thumbprint }
if ($Trust -and -not $inRoot) {
  # certutil runs without a window. Import-Certificate can wait for a confirmation
  # box, which never gets an answer on a build server and hangs the job.
  $certutil = Join-Path $env:SystemRoot "System32\certutil.exe"
  & $certutil -addstore -f -user Root $cerPath | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "certutil could not add the certificate to Root (exit $LASTEXITCODE)." }
  Write-Output "Added the test certificate to Trusted Root (current user)."
  $inRoot = $true
}
if (-not $inRoot) {
  Write-Output "Not trusted yet. Windows treats the signature as unverified until the certificate is in Trusted Root (-Trust)."
}

Write-Output ""
Write-Output "Certificate subject : $($cert.Subject)"
Write-Output "Thumbprint          : $($cert.Thumbprint)"
Write-Output "PFX                 : $pfxPath"
Write-Output "Password            : $Password"

if ($GithubEnv) {
  if (-not $env:GITHUB_ENV) { throw "-GithubEnv needs GITHUB_ENV to be set." }
  $base64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes($pfxPath))
  "CSC_LINK=$base64" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
  "CSC_KEY_PASSWORD=$Password" | Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
  Write-Output "Wrote CSC_LINK (base64 PFX) and CSC_KEY_PASSWORD to GITHUB_ENV."
}

# For a local build:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/sign_windows_test_cert.ps1
#   set CSC_LINK=<PFX path printed above>
#   set CSC_KEY_PASSWORD=<password printed above>
#   cmd /c scripts\build_windows.bat
