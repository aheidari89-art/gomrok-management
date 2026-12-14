#!/usr/bin/env bash
# Builds a RELEASE-signed Android APK.
# Needs JDK 17, Android SDK and Node. The keystore and its passwords never enter git.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND="$ROOT/frontend"
cd "$FRONTEND"

stage() { printf '\n[STAGE] %s\n' "$1"; }

stage "Release preflight: Node, JDK and Android SDK"
command -v node >/dev/null || { echo "[ERROR] Node.js 20+ is required."; exit 1; }
command -v npm >/dev/null || { echo "[ERROR] npm is required."; exit 1; }
command -v java >/dev/null || { echo "[ERROR] JDK 17 is required."; exit 1; }
if [ -z "${ANDROID_SDK_ROOT:-}" ] && [ -n "${ANDROID_HOME:-}" ]; then export ANDROID_SDK_ROOT="$ANDROID_HOME"; fi
if [ -z "${ANDROID_SDK_ROOT:-}" ] && [ -d "$LOCALAPPDATA/Android/Sdk" ]; then export ANDROID_SDK_ROOT="$LOCALAPPDATA/Android/Sdk"; fi
[ -n "${ANDROID_SDK_ROOT:-}" ] || { echo "[ERROR] Android SDK not found. Install it with Android Studio SDK Manager."; exit 1; }
export ANDROID_HOME="${ANDROID_HOME:-$ANDROID_SDK_ROOT}"

stage "API URL"
if [ -z "${VITE_API_BASE_URL:-}" ]; then
  VITE_API_BASE_URL="http://192.168.1.10:8000/api"
  echo "No API URL given: using $VITE_API_BASE_URL. Set the real address later in the app login screen."
fi
case "$VITE_API_BASE_URL" in
  *localhost*|*127.0.0.1*) echo "[ERROR] localhost / 127.0.0.1 cannot work from a phone."; exit 1 ;;
esac
export VITE_API_BASE_URL
echo "API URL: $VITE_API_BASE_URL"

stage "Release keystore"
KEYSTORE="${GOMROK_KEYSTORE_PATH:-$FRONTEND/release-keystore.jks}"
# Gradle is a Windows program. Give it a Windows path when this script runs in Git Bash.
if command -v cygpath >/dev/null 2>&1; then KEYSTORE="$(cygpath -m "$KEYSTORE")"; fi
ALIAS="${GOMROK_KEY_ALIAS:-gomrok}"
if [ -z "${GOMROK_KEYSTORE_PASSWORD:-}" ]; then
  read -r -s -p "Keystore password: " GOMROK_KEYSTORE_PASSWORD
  echo
  export GOMROK_KEYSTORE_PASSWORD
fi
export GOMROK_KEYSTORE_PASSWORD GOMROK_KEY_ALIAS="$ALIAS"
export GOMROK_KEY_PASSWORD="${GOMROK_KEY_PASSWORD:-$GOMROK_KEYSTORE_PASSWORD}"
export GOMROK_KEYSTORE_PATH="$KEYSTORE"

if [ ! -f "$KEYSTORE" ]; then
  KEYTOOL="$(command -v keytool || true)"
  if [ -z "$KEYTOOL" ] && [ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/keytool" ]; then KEYTOOL="$JAVA_HOME/bin/keytool"; fi
  [ -n "$KEYTOOL" ] || { echo "[ERROR] keytool not found. Install JDK 17."; exit 1; }
  echo "No keystore found. Creating $KEYSTORE"
  "$KEYTOOL" -genkeypair -v \
    -keystore "$KEYSTORE" -storetype PKCS12 \
    -alias "$ALIAS" -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass "$GOMROK_KEYSTORE_PASSWORD" -keypass "$GOMROK_KEY_PASSWORD" \
    -dname "CN=Gomrok Management, OU=Gomrok Soft, O=Gomrok Soft, C=IR"
else
  echo "Using keystore: $KEYSTORE"
fi

stage "Frontend dependencies"
if [ ! -d node_modules ]; then npm install; fi
npx cap telemetry off >/dev/null 2>&1 || true

stage "Frontend web build"
npm run build

stage "Capacitor sync"
npx cap sync android

stage "Android network policy"
CLEARTEXT=false
case "$VITE_API_BASE_URL" in http://*) CLEARTEXT=true ;; esac
# cap sync writes the mixed-content flag. Check it, because an APK that blocks HTTP
# shows "server not reachable" on the phone and looks like a network fault.
if [ "$CLEARTEXT" = "true" ]; then
  CONFIG="$FRONTEND/android/app/src/main/assets/capacitor.config.json"
  grep -q '"allowMixedContent": *true' "$CONFIG" || {
    echo "[ERROR] $CONFIG blocks HTTP. Check that VITE_API_BASE_URL is set before cap sync."
    exit 1
  }
fi
if command -v powershell.exe >/dev/null; then
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$ROOT/scripts/configure_android.ps1" \
    -Manifest "$FRONTEND/android/app/src/main/AndroidManifest.xml" -Cleartext "$CLEARTEXT"
else
  echo "PowerShell not found: keep the network policy as it is. Cleartext HTTP wanted: $CLEARTEXT"
fi

stage "Gradle assembleRelease"
cd "$FRONTEND/android"
chmod +x gradlew
./gradlew assembleRelease --no-daemon

stage "Verify and copy the APK"
APK="$FRONTEND/android/app/build/outputs/apk/release/app-release.apk"
[ -f "$APK" ] || { echo "[ERROR] Release APK not found."; exit 1; }
# Look for one name at a time. `ls` fails on a missing name, and with `set -o pipefail`
# that used to stop the script here without a message, before the copy below.
APKSIGNER="$(ls -1 "$ANDROID_SDK_ROOT"/build-tools/*/apksigner.bat 2>/dev/null | sort -V | tail -1 || true)"
if [ -z "$APKSIGNER" ]; then
  APKSIGNER="$(ls -1 "$ANDROID_SDK_ROOT"/build-tools/*/apksigner 2>/dev/null | sort -V | tail -1 || true)"
fi
if [ -n "$APKSIGNER" ] && [ -f "$APKSIGNER" ]; then
  "$APKSIGNER" verify --print-certs "$APK" || { echo "[ERROR] apksigner could not verify the APK. Is the keystore set?"; exit 1; }
else
  echo "apksigner not found: skipped signature verification."
fi
mkdir -p "$ROOT/dist"
cp "$APK" "$ROOT/dist/Gomrok-Management-Android-release.apk"
echo "Release APK: dist/Gomrok-Management-Android-release.apk"
echo "Keep $KEYSTORE and its passwords safe. Losing them blocks future updates of the same app."
