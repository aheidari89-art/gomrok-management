param(
  [string]$Manifest = 'android\app\src\main\AndroidManifest.xml',
  [string]$Cleartext = 'false'
)
# Sets android:usesCleartextTraffic on the <application> element.
# Called by build_android_debug.bat. Kept in a .ps1 file so cmd.exe never has to
# parse the regex / quotes (the old inline version broke when delayed expansion
# was active, because "!" was swallowed by cmd).
if (-not (Test-Path -LiteralPath $Manifest)) {
  Write-Host "[ERROR] AndroidManifest.xml not found: $Manifest"
  exit 2
}
$value = if ($Cleartext -ieq 'true') { 'true' } else { 'false' }
$attr  = 'android:usesCleartextTraffic="' + $value + '"'
$text  = [IO.File]::ReadAllText($Manifest)
$existing = 'android:usesCleartextTraffic\s*=\s*"[^"]*"'
if ($text -match $existing) {
  $text = [regex]::Replace($text, $existing, $attr)
} else {
  $text = ([regex]'<application').Replace($text, '<application ' + $attr, 1)
}
[IO.File]::WriteAllText($Manifest, $text, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "AndroidManifest: usesCleartextTraffic=$value"
exit 0
