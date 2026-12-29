// Fast update of the runnable Windows app folder (frontend/release/win-unpacked).
// It does not build the installer. It rebuilds only the part that changed:
//   - web files: npm run build, then swap dist/ inside resources/app.asar
//   - backend:   PyInstaller (incremental, no --clean), then copy to resources/backend
// Usage: node scripts/fast_windows.cjs [--frontend] [--backend] [--all]
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { verifyBackend } = require('./verify_windows_backend.cjs');

const root = path.resolve(__dirname, '..');
const frontendDir = path.join(root, 'frontend');
const releaseDir = process.env.GOMROK_RELEASE_DIR
  ? path.resolve(process.env.GOMROK_RELEASE_DIR)
  : path.join(frontendDir, 'release', 'win-unpacked');
const resourcesDir = path.join(releaseDir, 'resources');
const appAsar = path.join(resourcesDir, 'app.asar');
const bundledBackend = path.join(resourcesDir, 'backend');
const builtBackend = path.join(root, 'backend', 'dist', 'gomrok-backend');
const builtBackendExe = path.join(builtBackend, 'gomrok-backend.exe');
const pythonExe = path.join(root, 'backend', '.venv', 'Scripts', 'python.exe');
const asarCmd = path.join(frontendDir, 'node_modules', '.bin', 'asar.cmd');

const args = new Set(process.argv.slice(2));
const forceAll = args.has('--all');
const forceFrontend = forceAll || args.has('--frontend');
const forceBackend = forceAll || args.has('--backend');

function run(cmd, cmdArgs, cwd) {
  const result = spawnSync(cmd, cmdArgs, { cwd, stdio: 'inherit', shell: true });
  if (result.status !== 0) {
    throw new Error(`Command failed (${result.status}): ${cmd} ${cmdArgs.join(' ')}`);
  }
}

function fail(message) {
  console.error(`[ERROR] ${message}`);
  process.exit(1);
}

function newestMtime(target, exts) {
  if (!fs.existsSync(target)) return 0;
  const stat = fs.statSync(target);
  if (stat.isFile()) return exts && !exts.some(ext => target.endsWith(ext)) ? 0 : stat.mtimeMs;
  let newest = 0;
  for (const entry of fs.readdirSync(target, { withFileTypes: true })) {
    if (entry.name === '__pycache__' || entry.name === 'node_modules' || entry.name === 'dist') continue;
    const full = path.join(target, entry.name);
    const value = entry.isDirectory() ? newestMtime(full, exts) : newestMtime(full, exts);
    if (value > newest) newest = value;
  }
  return newest;
}

function isAppRunning() {
  const result = spawnSync('tasklist', ['/FI', 'IMAGENAME eq Gomrok Management.exe', '/NH'], { encoding: 'utf8' });
  return /Gomrok Management\.exe/i.test(result.stdout || '');
}

if (!fs.existsSync(appAsar) || !fs.existsSync(path.join(bundledBackend, 'gomrok-backend.exe'))) {
  fail('App folder is missing. Run scripts\\build_windows.bat once first.');
}
if (!fs.existsSync(asarCmd)) fail('asar tool is missing. Run npm install in frontend.');
if (!process.env.GOMROK_RELEASE_DIR && isAppRunning()) fail('Close Gomrok Management before you update the app folder.');

// ---------- Decide what to rebuild ----------
const frontendSourceTime = Math.max(
  newestMtime(path.join(frontendDir, 'src'), null),
  newestMtime(path.join(frontendDir, 'index.html'), null),
  newestMtime(path.join(frontendDir, 'package.json'), null),
  newestMtime(path.join(frontendDir, 'vite.config.ts'), null),
  newestMtime(path.join(frontendDir, 'public'), null)
);
const frontendNeedsBuild = forceFrontend || frontendSourceTime > fs.statSync(appAsar).mtimeMs;

const backendSourceTime = Math.max(
  newestMtime(path.join(root, 'backend', 'app'), ['.py']),
  newestMtime(path.join(root, 'backend', 'desktop_entry.py'), null),
  newestMtime(path.join(root, 'backend', 'requirements.txt'), null),
  newestMtime(path.join(root, 'backend', 'gomrok-backend.spec'), null)
);
const backendNeedsBuild = forceBackend || backendSourceTime > fs.statSync(path.join(bundledBackend, 'gomrok-backend.exe')).mtimeMs;

if (!frontendNeedsBuild && !backendNeedsBuild) {
  console.log('Nothing changed. The app folder is already current.');
  process.exit(0);
}

// ---------- Backend (PyInstaller) ----------
if (backendNeedsBuild) {
  console.log('[1/3] Build backend (incremental)...');
  if (!fs.existsSync(pythonExe)) fail('backend/.venv is missing. Run scripts\\build_windows.bat once first.');
  run(
    `"${pythonExe}"`,
    ['-m', 'PyInstaller', '--noconfirm', '--distpath', 'dist', '--workpath', 'build', 'gomrok-backend.spec'],
    path.join(root, 'backend')
  );

  console.log('[2/3] Copy backend into the app folder...');
  fs.rmSync(bundledBackend, { recursive: true, force: true });
  fs.cpSync(builtBackend, bundledBackend, { recursive: true });
  verifyBackend(bundledBackend);
}

// ---------- Frontend (web files inside app.asar) ----------
if (frontendNeedsBuild) {
  console.log('[3/3] Build web files and update app.asar...');
  run('npm', ['run', 'build'], frontendDir);
  const tempDir = path.join(os.tmpdir(), 'gomrok-asar-fast');
  fs.rmSync(tempDir, { recursive: true, force: true });
  run(`"${asarCmd}"`, ['extract', `"${appAsar}"`, `"${tempDir}"`], frontendDir);
  fs.rmSync(path.join(tempDir, 'dist'), { recursive: true, force: true });
  fs.cpSync(path.join(frontendDir, 'dist'), path.join(tempDir, 'dist'), { recursive: true });
  const newAsar = path.join(resourcesDir, 'app.asar.new');
  fs.rmSync(newAsar, { force: true });
  run(`"${asarCmd}"`, ['pack', `"${tempDir}"`, `"${newAsar}"`], frontendDir);
  fs.rmSync(appAsar, { force: true });
  fs.renameSync(newAsar, appAsar);
  fs.rmSync(tempDir, { recursive: true, force: true });
}

console.log('App folder updated: frontend\\release\\win-unpacked\\Gomrok Management.exe');
console.log(`  web files: ${frontendNeedsBuild ? 'updated' : 'unchanged'}`);
console.log(`  backend:   ${backendNeedsBuild ? 'updated' : 'unchanged'}`);
