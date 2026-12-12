const fs = require('node:fs');
const path = require('node:path');

function verifyBackend(directory) {
  const executable = path.join(directory, 'gomrok-backend.exe');
  if (!fs.existsSync(executable) || !fs.statSync(executable).isFile() || fs.statSync(executable).size === 0) {
    throw new Error(`Missing or empty bundled API executable: ${executable}`);
  }
  const runtime = path.join(directory, '_internal');
  if (!fs.existsSync(runtime) || !fs.statSync(runtime).isDirectory() || fs.readdirSync(runtime).length === 0) {
    throw new Error(`Missing or empty PyInstaller runtime directory: ${runtime}`);
  }
}

module.exports = { verifyBackend };
if (require.main === module) {
  try {
    const directory = process.argv[2];
    if (!directory) throw new Error('Specify the bundled backend directory.');
    verifyBackend(path.resolve(directory));
    console.log('Bundled Windows API executable and runtime verified.');
  } catch (error) {
    console.error(`[ERROR] ${error.message}`);
    process.exitCode = 1;
  }
}