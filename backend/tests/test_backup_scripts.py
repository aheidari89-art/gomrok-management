"""Run the real deployment backup/restore scripts with fake pg_dump and psql binaries.

This proves the offline part of the restore drill on any machine: encrypted primary and offsite
copies, tamper detection, and restoring databases and files from the offsite copy alone.
A real PostgreSQL drill runs in .github/workflows/backup-drill.yml.
"""
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKUP_SCRIPT = ROOT / "deployment" / "backup" / "backup_once.sh"
RESTORE_SCRIPT = ROOT / "deployment" / "backup" / "restore_backup.sh"
SH = shutil.which("sh")
OPENSSL = shutil.which("openssl")

pytestmark = pytest.mark.skipif(not SH or not OPENSSL, reason="sh and openssl are needed for script tests")

PG_DUMP_STUB = """#!/bin/sh
db=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --dbname) db="$2"; shift 2 ;;
    --dbname=*) db="${1#--dbname=}"; shift ;;
    *) shift ;;
  esac
done
cat "$FAKE_PG_STATE/${db}"
"""

PSQL_STUB = """#!/bin/sh
db=""
sql=""
file=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --dbname) db="$2"; shift 2 ;;
    --dbname=*) db="${1#--dbname=}"; shift ;;
    -c) sql="$2"; shift 2 ;;
    -f) file="$2"; shift 2 ;;
    *) shift ;;
  esac
done
if [ -n "$file" ]; then
  cp "$file" "$FAKE_PG_STATE/${db}.restored"
  printf 'RESTORE %s\\n' "$db" >> "$FAKE_PG_STATE/psql.log"
  exit 0
fi
if [ -n "$sql" ]; then
  printf 'SQL[%s] %s\\n' "$db" "$sql" >> "$FAKE_PG_STATE/psql.log"
  case "$sql" in
    *"SELECT 1 FROM pg_database"*)
      name="$(printf '%s' "$sql" | sed -n "s/.*datname = '\\([^']*\\)'.*/\\1/p")"
      if [ -f "$FAKE_PG_STATE/${name}.restored" ] || [ -f "$FAKE_PG_STATE/${name}" ]; then
        echo 1
      fi
      exit 0 ;;
    *"CREATE DATABASE"*) exit 0 ;;
  esac
  exit 0
fi
input="$(cat)"
case "$input" in
  *"SELECT datname FROM pg_database"*)
    cat "$FAKE_PG_STATE/tenant-databases.txt" 2>/dev/null || true
    ;;
esac
exit 0
"""


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8", newline="\n")
    os.chmod(path, 0o755)


def _make_env(tmp_path: Path):
    state = tmp_path / "pg-state"
    state.mkdir()
    stub_bin = tmp_path / "stub-bin"
    stub_bin.mkdir()
    _write_executable(stub_bin / "pg_dump", PG_DUMP_STUB)
    _write_executable(stub_bin / "psql", PSQL_STUB)
    (state / "gomrok").write_text(
        "CREATE TABLE drill (id integer, name text);\nINSERT INTO drill VALUES (1, 'before-backup');\n",
        encoding="utf-8", newline="\n")
    (state / "gomrok_branch").write_text(
        "CREATE TABLE drill (id integer, name text);\nINSERT INTO drill VALUES (1, 'tenant-before-backup');\n",
        encoding="utf-8", newline="\n")
    (state / "tenant-databases.txt").write_text("gomrok_branch\n", encoding="utf-8", newline="\n")

    dirs = {
        "backups": tmp_path / "backups",
        "offsite": tmp_path / "offsite",
        "documents": tmp_path / "documents",
        "exports": tmp_path / "exports",
        "systems": tmp_path / "systems",
        "inbox": tmp_path / "accounting_inbox",
    }
    files = {
        dirs["documents"] / "a.txt": "document-content",
        dirs["exports"] / "b.txt": "export-content",
        dirs["systems"] / "branch" / "documents" / "c.txt": "system-document-content",
        dirs["inbox"] / "d.txt": "accounting-inbox-content",
    }
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")

    env = dict(os.environ)
    env.update({
        "POSTGRES_HOST": "db",
        "POSTGRES_DB": "gomrok",
        "POSTGRES_USER": "gomrok",
        "POSTGRES_PASSWORD": "drill-password",
        "BACKUP_ENCRYPTION_KEY": "offline-drill-test-key",
        "BACKUPS_DIR": dirs["backups"].as_posix(),
        "BACKUP_OFFSITE_DIR": dirs["offsite"].as_posix(),
        "DOCUMENTS_DIR": dirs["documents"].as_posix(),
        "EXPORTS_DIR": dirs["exports"].as_posix(),
        "SYSTEMS_DIR": dirs["systems"].as_posix(),
        "ACCOUNTING_INBOX_DIR": dirs["inbox"].as_posix(),
        "FAKE_PG_STATE": state.as_posix(),
        "PATH": stub_bin.as_posix() + os.pathsep + env.get("PATH", ""),
    })
    return env, dirs, state, files


def _run_script(script: Path, env: dict, *args: str):
    return subprocess.run([SH, str(script), *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def test_backup_encrypts_copies_offsite_rejects_tampering_and_restores_from_offsite(tmp_path):
    env, dirs, state, files = _make_env(tmp_path)

    backup = _run_script(BACKUP_SCRIPT, env)
    assert backup.returncode == 0, backup.stdout + backup.stderr

    primary_files = _snapshot(dirs["backups"])
    offsite_files = _snapshot(dirs["offsite"])
    assert primary_files == offsite_files
    manifests = [name for name in offsite_files if name.startswith("SHA256-") and name.endswith(".txt")]
    assert len(manifests) == 1
    manifest_name = manifests[0]
    stamp = manifest_name[len("SHA256-"):-len(".txt")]
    expected_names = {
        f"database-{stamp}.sql.gz.enc", f"database-{stamp}.sql.gz.enc.hmac",
        f"documents-{stamp}.tar.gz.enc", f"documents-{stamp}.tar.gz.enc.hmac",
        f"exports-{stamp}.tar.gz.enc", f"exports-{stamp}.tar.gz.enc.hmac",
        f"systems-{stamp}.tar.gz.enc", f"systems-{stamp}.tar.gz.enc.hmac",
        f"accounting-inbox-{stamp}.tar.gz.enc", f"accounting-inbox-{stamp}.tar.gz.enc.hmac",
        f"tenants/tenant-gomrok_branch-{stamp}.sql.gz.enc",
        f"tenants/tenant-gomrok_branch-{stamp}.sql.gz.enc.hmac",
        manifest_name,
    }
    assert set(offsite_files) == expected_names
    assert not [p for p in dirs["backups"].rglob(".staging.*")]

    # The encrypted files contain no plaintext, and every manifest digest matches the offsite copy.
    for name, data in offsite_files.items():
        if not name.endswith(".enc"):
            continue
        for value in (b"before-backup", b"tenant-before-backup", b"document-content",
                      b"export-content", b"system-document-content", b"accounting-inbox-content"):
            assert value not in data
    for line in offsite_files[manifest_name].decode("utf-8").splitlines():
        digest, relative = line.split(" ", 1)
        relative = relative.lstrip(" *")
        expected = hashlib.sha256(offsite_files[relative]).hexdigest()
        assert digest == expected

    # Tampering with the offsite copy must stop the restore before live data is touched.
    tampered_name = f"documents-{stamp}.tar.gz.enc"
    original = offsite_files[tampered_name]
    tampered = bytes([original[0] ^ 0xFF]) + original[1:]
    (dirs["offsite"] / tampered_name).write_bytes(tampered)
    refused = _run_script(RESTORE_SCRIPT, {**env, "BACKUPS_DIR": dirs["offsite"].as_posix()}, stamp)
    assert refused.returncode != 0
    assert "Checksum verification failed" in refused.stderr
    assert not (state / "gomrok.restored").exists()
    assert (dirs["documents"] / "a.txt").read_text(encoding="utf-8") == "document-content"

    # Rewriting the manifest hides the checksum change, but the HMAC needs the secret key.
    manifest_path = dirs["offsite"] / manifest_name
    original_manifest = manifest_path.read_bytes()
    manifest_path.write_text(original_manifest.decode("utf-8").replace(
        hashlib.sha256(original).hexdigest(), hashlib.sha256(tampered).hexdigest()), encoding="utf-8")
    forged = _run_script(RESTORE_SCRIPT, {**env, "BACKUPS_DIR": dirs["offsite"].as_posix()}, stamp)
    assert forged.returncode != 0
    assert "Authentication failed" in forged.stderr
    assert not (state / "gomrok.restored").exists()
    assert (dirs["documents"] / "a.txt").read_text(encoding="utf-8") == "document-content"
    (dirs["offsite"] / tampered_name).write_bytes(original)
    manifest_path.write_bytes(original_manifest)

    # Simulate losing the databases, the files and the primary backup folder.
    for db_file in (state / "gomrok", state / "gomrok_branch"):
        db_file.unlink()
    for path in files:
        path.unlink()
    (dirs["documents"] / "stale-after-backup.txt").write_text("stale", encoding="utf-8")
    (dirs["exports"] / "stale-after-backup.txt").write_text("stale", encoding="utf-8")
    shutil.rmtree(dirs["backups"])

    restore = _run_script(RESTORE_SCRIPT, {**env, "BACKUPS_DIR": dirs["offsite"].as_posix()}, stamp)
    assert restore.returncode == 0, restore.stdout + restore.stderr

    main_sql = (state / "gomrok.restored").read_text(encoding="utf-8")
    tenant_sql = (state / "gomrok_branch.restored").read_text(encoding="utf-8")
    assert "DROP SCHEMA public CASCADE; CREATE SCHEMA public;" in main_sql
    assert "before-backup" in main_sql
    assert "tenant-before-backup" in tenant_sql
    psql_log = (state / "psql.log").read_text(encoding="utf-8")
    assert "RESTORE gomrok" in psql_log
    assert 'CREATE DATABASE "gomrok_branch"' in psql_log
    assert "RESTORE gomrok_branch" in psql_log
    for path, content in files.items():
        assert path.read_text(encoding="utf-8") == content
    assert not (dirs["documents"] / "stale-after-backup.txt").exists()
    assert not (dirs["exports"] / "stale-after-backup.txt").exists()


def test_backup_refuses_same_or_broken_offsite_folder_without_publishing_locally(tmp_path):
    env, dirs, _state, _files = _make_env(tmp_path)

    same = _run_script(BACKUP_SCRIPT, {**env, "BACKUP_OFFSITE_DIR": dirs["backups"].as_posix()})
    assert same.returncode != 0
    assert "must be a different folder" in same.stderr
    assert not dirs["backups"].exists() or not _snapshot(dirs["backups"])
    assert not dirs["offsite"].exists() or not _snapshot(dirs["offsite"])

    blocker = tmp_path / "offsite-is-a-file"
    blocker.write_text("not a folder", encoding="utf-8")
    broken = _run_script(BACKUP_SCRIPT, {**env, "BACKUP_OFFSITE_DIR": blocker.as_posix()})
    assert broken.returncode != 0
    # No local manifest and no leftover staging folder when the offsite copy cannot be built.
    assert not list(dirs["backups"].glob("SHA256-*.txt"))
    assert not list(dirs["backups"].glob("*.enc"))
    assert not list(dirs["backups"].glob(".staging.*"))
