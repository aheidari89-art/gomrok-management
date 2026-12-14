# Makes a self-signed code-signing certificate for internal test builds of the
# Windows installer, and prints the electron-builder signing variables.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/sign_windows_test_cert.ps1
#   -GithubEnv appends CSC_LINK (base64 PFX) and CSC_KEY_PASSWORD to $env:GITHUB_ENV.
#   -Trust     puts the certificate in the "Trusted Root Certification Authorities"
#              store of the current user. Windows reports a signature as Valid only
#              when the chain is trusted, and the update signature check needs that.
#
# openssl makes the key and the certificate. New-SelfSignedCertificate hung on the
# Windows build server, so it is not used.
#
# A self-signed certificate is for internal testing only. Public downloads need a
# certificate from a real certificate authority.
#
# To delete the test certificate later, open certmgr.msc and remove
# "Gomrok Test Signing" from Personal and from Trusted Root Certification
# Authorities. Windows does not let a script delete a root certificate.
param(
  [string]$OutDir = (Join-Path $env:TEMP "gomrok-test-cert"),
  [string]$Subject = "CN=Gomrok Test Signing",
  [string]$Password = "gomrok-test-cert",
  [switch]$Trust,
  [switch]$GithubEnv
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Path $OutDir | Out-Null }
$keyPath = Join-Path $OutDir "gomrok-test-signing.key"
$cerPath = Join-Path $OutDir "gomrok-test-signing.cer"
$pfxPath = Join-Path $OutDir "gomrok-test-signing.pfx"

$openssl = (Get-Command openssl.exe -ErrorAction SilentlyContinue).Source
if (-not $openssl) {
  $candidate = "C:\Program Files\Git\usr\bin\openssl.exe"
  if (Test-Path $candidate) { $openssl = $candidate }
}
if (-not $openssl) { throw "openssl was not found. Install Git for Windows, which includes openssl.exe." }

if (-not (Test-Path $pfxPath)) {
  Write-Output "Creating a self-signed code-signing certificate with openssl: $Subject"
  # Windows rejects a signature when the signer certificate also carries CA
  # constraints ("basic constraint extension has not been observed"), so the
  # certificate looks like the one New-SelfSignedCertificate made before:
  # end-entity key usage, code signing EKU, no basic constraints.
  $cn = $Subject -replace '^CN=', ''
  $configPath = Join-Path $OutDir "gomrok-test-signing.cnf"
  @"
[req]
distinguished_name = dn
x509_extensions = v3_req
prompt = no

[dn]
CN = $cn

[v3_req]
keyUsage = critical, digitalSignature
extendedKeyUsage = codeSigning
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
"@ | Out-File -FilePath $configPath -Encoding ascii
  & $openssl req -x509 -newkey rsa:3072 -sha256 -days 730 -nodes `
    -keyout $keyPath -out $cerPath -config $configPath
  if ($LASTEXITCODE -ne 0) { throw "openssl could not create the certificate (exit $LASTEXITCODE)." }
  $env:GOMROK_TEST_CERT_PASS = $Password
  & $openssl pkcs12 -export -out $pfxPath -inkey $keyPath -in $cerPath -passout "env:GOMROK_TEST_CERT_PASS"
  if ($LASTEXITCODE -ne 0) { throw "openssl could not create the PFX (exit $LASTEXITCODE)." }
} else {
  Write-Output "Using the existing test certificate: $pfxPath"
}

$certutil = Join-Path $env:SystemRoot "System32\certutil.exe"
$flags = [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet
$cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($pfxPath, $Password, $flags)
$thumbprint = $cert.Thumbprint
$inRoot = $false

$inRoot = @(Get-ChildItem Cert:\CurrentUser\Root -ErrorAction SilentlyContinue |
  Where-Object { $_.Thumbprint -eq $thumbprint }).Count -gt 0
if ($Trust -and -not $inRoot) {
  # Import-Certificate asks for a confirmation window on the root store and fails or
  # waits on a build server. The store API writes without any window.
  $rootStore = New-Object System.Security.Cryptography.X509Certificates.X509Store("Root", "CurrentUser")
  $rootStore.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
  try { $rootStore.Add($cert) } finally { $rootStore.Close() }
  Write-Output "Added the test certificate to Trusted Root (current user)."
  $inRoot = $true
}
if (-not $inRoot) {
  Write-Output "Not trusted yet. Windows treats the signature as unverified until the certificate is in Trusted Root (-Trust)."
}

Write-Output ""
Write-Output "Certificate subject : $Subject"
Write-Output "Thumbprint          : $thumbprint"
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
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/sign_windows_test_cert.ps1 -Trust
#   set CSC_LINK=<PFX path printed above>
#   set CSC_KEY_PASSWORD=<password printed above>
#   cmd /c scripts\build_windows.bat
