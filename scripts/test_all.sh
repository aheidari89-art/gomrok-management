#!/usr/bin/env bash
# Run the backend API tests and the frontend UI tests with one command.
# Usage: bash scripts/test_all.sh   (Git Bash on Windows, or any POSIX shell)
# Both suites run even when one fails, then the exit code is reported.
set -u

root="$(cd "$(dirname "$0")/.." && pwd)"
status=0

# First interpreter that can import pytest: $PYTHON, then the project venv, then PATH.
pick_python() {
  for candidate in "${PYTHON:-}" ".venv/Scripts/python.exe" ".venv/bin/python" python3 python; do
    [ -n "$candidate" ] || continue
    if [ -x "$candidate" ] || command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c "import pytest" >/dev/null 2>&1; then
        echo "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

echo "== بک‌اند: pytest =="
cd "$root/backend" || exit 1
if python_bin="$(pick_python)"; then
  echo "مفسر: $python_bin"
  PYTHONPATH=. "$python_bin" -m pytest -q || status=1
else
  echo "پایتونی با pytest پیدا نشد. در backend دستور pip install -r requirements.txt و pip install pytest را اجرا کنید یا متغیر PYTHON را تنظیم کنید." >&2
  status=1
fi

echo
echo "== فرانت‌اند: vitest =="
cd "$root/frontend" || exit 1
if [ ! -d node_modules ]; then
  echo "پوشه node_modules نیست. نخست در frontend دستور npm install را اجرا کنید." >&2
  status=1
else
  npm test || status=1
fi

echo
if [ "$status" -eq 0 ]; then
  echo "همهٔ تست‌ها پاس شدند."
else
  echo "دست‌کم یک مجموعه تست شکست خورد." >&2
fi
exit "$status"
