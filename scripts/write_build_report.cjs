const fs = require('node:fs');
const path = require('node:path');

function inferStage(logText, fallbackStage) {
  const matches = [...logText.matchAll(/^\[STAGE\]\s*(.+)$/gim)];
  const last = matches.at(-1);
  return last?.[1]?.trim() || fallbackStage || 'Unknown build stage';
}

function suggestRemedy(platform, stage, logText) {
  const text = `${stage}\n${logText}`.toLowerCase();
  const has = pattern => pattern.test(text);

  if (has(/non-english|non_ascii|non-ascii|aapt2.*path|path.*unicode/)) {
    return 'پوشه پروژه را به یک مسیر کاملاً انگلیسی و ساده مثل C:\\GomrokManagement منتقل کنید و ساخت را دوباره اجرا کنید.';
  }
  if (has(/wincodesign|symbolic link|required privilege/)) {
    return 'سرویس امضای دیجیتال برای این پروژه لازم نیست. پوشه %LOCALAPPDATA%\\electron-builder\\Cache\\winCodeSign را حذف کنید و همین نسخه از اسکریپت را دوباره اجرا کنید؛ گزینه signAndEditExecutable باید false بماند.';
  }
  if (platform === 'Android' && has(/api url|localhost|127\.0\.0\.1/)) {
    return 'نشانی API را با http:// یا https:// وارد کنید. برای گوشی از IP شبکه رایانه استفاده کنید، نه localhost یا 127.0.0.1؛ اگر هنوز سرور ندارید Enter بزنید.';
  }
  if (platform === 'Android' && has(/java_home|jdk 17|jdk 21|javac|java version|requires java/)) {
    return 'JDK 21 کامل را نصب کنید و JAVA_HOME و PATH را به همان نسخه اشاره دهید. در Command Prompt خروجی java -version و javac -version باید 21 باشد.';
  }
  if (platform === 'Android' && has(/android sdk|android_sdk_root|android_home|sdkmanager|platform-tools|licenses?/)) {
    return 'در Android Studio از SDK Manager گزینه‌های Android SDK Platform و Platform-tools را نصب کنید، ANDROID_SDK_ROOT را به پوشه SDK بدهید و مجوزهای SDK را بپذیرید.';
  }
  if (platform === 'Android' && has(/cap add android|cap sync|capacitor/)) {
    return 'در پوشه frontend دستورهای npx cap sync android و سپس scripts\\build_android_debug.bat را اجرا کنید. اگر پروژه Android ناقص است، پوشه frontend\\android را حذف کنید تا دوباره ساخته شود.';
  }
  if (platform === 'Android' && has(/could not resolve|could not download|connection timed out|gradle.*download|dl\.google\.com/)) {
    return 'اتصال اینترنت، VPN یا تنظیمات پروکسی را بررسی کنید تا dl.google.com و services.gradle.org در دسترس باشند؛ سپس ساخت اندروید را دوباره اجرا کنید.';
  }
  if (platform === 'Android' && has(/gradle|assembledebug/)) {
    return 'آخرین خطای Gradle را در android-build.log بررسی کنید. در پوشه frontend\\android دستور gradlew.bat assembleDebug --stacktrace را اجرا کنید؛ اگر کش خراب است، پوشه frontend\\android\\.gradle را حذف و دوباره بسازید.';
  }
  if (platform === 'Windows' && has(/pyinstaller|gomrok-backend|bundled api|desktop_entry/)) {
    return 'Python 3.11 یا جدیدتر را بررسی کنید، پوشه backend\\dist را حذف کنید و ساخت ویندوز را دوباره اجرا کنید. وجود backend\\dist\\gomrok-backend\\gomrok-backend.exe و پوشه _internal را کنترل کنید.';
  }
  if (platform === 'Windows' && has(/pip install|python dependency|virtual environment|failed building wheel/)) {
    return 'اتصال اینترنت را بررسی کنید و در backend\\.venv دستور python -m pip install --upgrade pip و سپس python -m pip install -r backend\\requirements.txt pyinstaller را اجرا کنید.';
  }
  if (platform === 'Windows' && has(/frontend web build|error ts\d+|typescript|vite build/)) {
    return 'در پوشه frontend دستور npm run build را بدون لاگ اجرا کنید تا اولین خطای TypeScript یا Vite مشخص شود؛ پس از اصلاح آن، ساخت ویندوز را دوباره اجرا کنید.';
  }
  if (has(/npm err!.*(eacces|eperm)|operation not permitted|access is denied/)) {
    return 'برنامه و همه پنجره‌های Node را ببندید، سطح دسترسی آنتی‌ویروس را بررسی کنید و پوشه frontend\\node_modules را حذف کنید؛ سپس ساخت را دوباره اجرا کنید.';
  }
  if (platform === 'Windows' && has(/setup\.exe|installer|electron-builder|electron installer/)) {
    return 'برنامه نصب‌شده و پنجره‌های آن را ببندید، پوشه frontend\\release را حذف کنید و ساخت ویندوز را دوباره اجرا کنید. اگر آنتی‌ویروس فایل را قرنطینه کرده، گزارش آن را بررسی کنید.';
  }
  if (platform === 'Android' && has(/apk.*(empty|not found)|apk artifact/)) {
    return 'خروجی frontend\\android\\app\\build\\outputs\\apk\\debug را بررسی کنید و gradlew.bat clean assembleDebug را در پوشه frontend\\android اجرا کنید.';
  }
  return 'گزارش کامل را در فایل لاگ بالا باز کنید و اولین خطای بعد از مرحله اعلام‌شده را بررسی کنید. برنامه و فایل‌های خروجی را ببندید و همان ساخت جداگانه را دوباره اجرا کنید؛ اگر خطا باقی ماند، فایل گزارش شکست و لاگ جزئیات را ارسال کنید.';
}

function tailLines(logText, count = 35) {
  return logText.split(/\r?\n/).slice(-count).join('\n').slice(-10000);
}

function createFailureReport({ platform, fallbackStage, exitCode, logPath, logText }) {
  const stage = inferStage(logText, fallbackStage);
  const remedy = suggestRemedy(platform, stage, logText);
  const report = [
    'گزارش شکست ساخت Gomrok Management',
    `نسخه: ${platform}`,
    `مرحله ناموفق: ${stage}`,
    `کد خروج: ${exitCode}`,
    `زمان: ${new Date().toISOString()}`,
    `فایل گزارش کامل: ${logPath}`,
    '',
    'راهکار پیشنهادی:',
    remedy,
    '',
    `آخرین خطوط ${logPath}:`,
    tailLines(logText) || '(لاگ خالی است یا خوانده نشد.)',
    '',
  ].join('\r\n');
  return { report, stage, remedy };
}

function writeFailureReport(options) {
  let logText = '';
  try {
    logText = fs.readFileSync(options.logPath, 'utf8');
  } catch (error) {
    logText = `[Could not read build log: ${error.message}]`;
  }
  const result = createFailureReport({ ...options, logText });
  fs.mkdirSync(path.dirname(options.reportPath), { recursive: true });
  result.report += `فایل گزارش شکست: ${options.reportPath}\r\n`;
  if (options.summaryPath) {
    fs.appendFileSync(
      options.summaryPath,
      `\r\nBUILD_FAILURE platform=${options.platform} stage=${JSON.stringify(result.stage)} exitCode=${options.exitCode} report=${JSON.stringify(options.reportPath)}\r\n`,
      'utf8',
    );
  }
  fs.writeFileSync(options.reportPath, `\uFEFF${result.report}`, 'utf8');
  return result;
}

function parseArgs(argv) {
  const result = {};
  for (let index = 0; index < argv.length; index += 2) {
    const key = argv[index];
    if (!key?.startsWith('--') || index + 1 >= argv.length) {
      throw new Error('Arguments must be --name value pairs.');
    }
    result[key.slice(2)] = argv[index + 1];
  }
  return result;
}

if (require.main === module) {
  try {
    const args = parseArgs(process.argv.slice(2));
    for (const name of ['platform', 'stage', 'exit-code', 'log', 'report']) {
      if (!args[name]) throw new Error(`Missing --${name}`);
    }
    const result = writeFailureReport({
      platform: args.platform,
      fallbackStage: args.stage,
      exitCode: Number(args['exit-code']),
      logPath: path.resolve(args.log),
      reportPath: path.resolve(args.report),
      ...(args.summary ? { summaryPath: path.resolve(args.summary) } : {}),
    });
    process.stdout.write(result.report);
  } catch (error) {
    console.error(`[ERROR] Could not create build failure report: ${error.message}`);
    process.exitCode = 1;
  }
}

module.exports = { createFailureReport, inferStage, suggestRemedy, writeFailureReport };
