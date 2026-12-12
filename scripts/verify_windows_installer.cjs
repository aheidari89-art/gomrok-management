const fs = require('node:fs');
const path = require('node:path');

function findWindowsInstaller(directory) {
  const entries = fs.existsSync(directory) ? fs.readdirSync(directory, { withFileTypes: true }) : [];
  const installers = entries
    .filter(entry => entry.isFile() && /Setup\.exe$/i.test(entry.name))
    .map(entry => entry.name)
    .filter(name => fs.statSync(path.join(directory, name)).size > 0)
    .sort();

  if (installers.length === 0) {
    throw new Error(`Expected one non-empty *Setup.exe installer in ${directory}; found none.`);
  }
  if (installers.length > 1) {
    throw new Error(`Expected one installer in ${directory}; found: ${installers.join(', ')}`);
  }
  return path.join(directory, installers[0]);
}

if (require.main === module) {
  try {
    console.log(`Windows installer verified: ${findWindowsInstaller(process.argv[2] || 'release')}`);
  } catch (error) {
    console.error(`[ERROR] ${error.message}`);
    process.exitCode = 1;
  }
}

module.exports = { findWindowsInstaller };
