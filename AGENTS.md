- Explicitly build the Windows API into backend/dist/gomrok-backend and validate both the source bundle and Electron resources/backend output; this keeps PyInstaller, electron-builder and the launcher on the same layout.
- Desktop renderer is loaded with loadFile, so Vite `base` must stay './' (absolute asset paths give a blank window).
- AI log analysis: backend /api/admin/ai-diagnose forwards to the Lovable-hosted endpoint (settings.ai_diagnose_url) with a shared Bearer token saved by the admin; never ship the AI key in the app.
- Initial admin credentials are admin/admin everywhere; bootstrap password skips the strength policy (user requirement).

- Desktop app reaches its bundled backend without internet: gate server calls with serverReachable(), never navigator.onLine alone (offline Windows disabled accounting export).
- New user columns must be added in both an Alembic migration and schema_guards.ensure_user_columns, because desktop uses create_all which never alters existing tables.
- Plates are stored canonically as 12ب345-67 (Iranian) or uppercase Latin (transit) and always rendered via PlateView/plateText with LTR isolation, so RTL text cannot reorder them.
- Generated and uploaded file names use the Jalali stamp from services/jalali.file_stamp / date.fileStamp (YYYYMMDD-HHMMSS) so backups, reports and documents sort by date.
- Module visibility is display control: rules live in app_settings 'modules' plus users.allowed_modules; users/settings screens always stay visible to ADMIN.

- Case status buttons come only from frontend/src/services/caseActions.ts so every section shows the same allowed actions.
- Backup settings live in AppSetting key "backup" (services/backup.py); the auto-backup thread checks every 10 minutes and skips when ENVIRONMENT=test.
- Unexpected server errors go through the global handler in main.py, which records them in var/errors.jsonl with a short reference shown to the user.
- Accounting batches belong to one accountant (export_batches.recipient_id) and carry tags; ACCOUNTING users only ever see their own batches and trailers (get_batch_for + sync/bootstrap), so several accountants can share the system.
- A trailer is hard-deleted only through an approved case_deletion_requests row (accountant requests, ADMIN decides); sync/bootstrap returns deleted_case_ids so devices drop cached copies.
- Single-user edition: SINGLE_USER_MODE=true (settings.single_user_mode) is set by the desktop shell. The owner is the bootstrap ADMIN (services/single_user.get_owner); ADMIN already passes every role check, so no permission rule changes. Flows that need a second person are collapsed in the router (recipients = owner, POST /cases/{id}/delete-now) and /api/users is closed with 409; the frontend hides users/transfer/imports through `singleUser`, never through role checks.
- Auto sign-in is POST /api/auth/local-session: loopback caller + X-Local-Token (LOCAL_SESSION_TOKEN, random per launch, handed to the page through the preload `gomrokDesktop.localToken`). The app lock lives in AppSetting key "single_user" and turns auto sign-in off; it is ON when the row has no `lock` key (owner requirement: every start asks for the password), and passwords have no length or character policy. /api/mode is public and tells the page which path to take.
- The dedicated database is ONE SQLite file (default rollback journal, no WAL) because the desktop shell hard-kills the backend on quit and users copy the file as a backup; do not switch it to WAL without changing that story. The single-user edition has no Alembic step: it runs create_all + schema_guards on start, so every new column still needs both a migration and a guard.
- window.prompt() does not work in Electron; ask for text with an inline field (see the delete-case reason in CaseDetails).
- Single-user screens have NO sync layer: when `singleUser` is true App.tsx writes with plain api() calls and `loadLocal` re-reads GET /sync/bootstrap (all unfinished trailers + the latest single_user.FINISHED_CASES_IN_LIST finished ones). IndexedDB and the queue are only used by the multi-user/Android builds, so every new write path needs a `singleUser` branch next to its queue branch.

