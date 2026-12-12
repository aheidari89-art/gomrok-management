const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createFailureReport, writeFailureReport } = require('./write_build_report.cjs');

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gomrok-build-report-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test('Windows report identifies the last completed stage marker and winCodeSign remedy', () => {
  const result = createFailureReport({
    platform: 'Windows',
    fallbackStage: 'Unknown',
    exitCode: 1,
    logPath: 'D:\\project\\build-logs\\windows-build.log',
    logText: '[STAGE] Frontend web build\r\n[STAGE] Electron installer packaging\r\nCannot create symbolic link in winCodeSign: A required privilege is not held by the client',
  });
  assert.equal(result.stage, 'Electron installer packaging');
  assert.match(result.remedy, /winCodeSign/);
  assert.match(result.report, /مرحله ناموفق: Electron installer packaging/);
  assert.match(result.report, /windows-build\.log/);
});

test('Android report gives the JDK 17 remedy from a Gradle failure', () => {
  const result = createFailureReport({
    platform: 'Android',
    fallbackStage: 'Unknown',
    exitCode: 2,
    logPath: 'D:\\project\\build-logs\\android-build.log',
    logText: '[STAGE] Gradle assembleDebug\nJAVA_HOME does not point to JDK 17',
  });
  assert.equal(result.stage, 'Gradle assembleDebug');
  assert.match(result.remedy, /JDK 17/);
  assert.match(result.report, /کد خروج: 2/);
});

test('an unmarked copy failure keeps its stage and gets a contextual remedy', () => {
  const result = createFailureReport({
    platform: 'Windows',
    fallbackStage: 'Copy installer to dist',
    exitCode: 1,
    logPath: 'windows-build.log',
    logText: 'copy failed',
  });
  assert.equal(result.stage, 'Copy installer to dist');
  assert.match(result.remedy, /frontend\\release/);
});

test('report writer saves the report and appends its path to the main log', t => {
  const dir = fixture(t);
  const logPath = path.join(dir, 'windows-build.log');
  const summaryPath = path.join(dir, 'build-all.log');
  const reportPath = path.join(dir, 'windows-failure-report.txt');
  fs.writeFileSync(logPath, '[STAGE] Verify packaged API\nMissing gomrok-backend.exe');
  fs.writeFileSync(summaryPath, 'build started');
  const result = writeFailureReport({
    platform: 'Windows', fallbackStage: 'Unknown', exitCode: 1, logPath, summaryPath, reportPath,
  });
  assert.equal(result.stage, 'Verify packaged API');
  assert.match(fs.readFileSync(reportPath, 'utf8'), /فایل گزارش شکست:/);
  assert.match(fs.readFileSync(summaryPath, 'utf8'), /windows-failure-report\.txt/);
});
