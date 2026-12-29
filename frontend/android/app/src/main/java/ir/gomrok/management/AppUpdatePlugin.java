package ir.gomrok.management;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.content.pm.SigningInfo;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import androidx.core.content.FileProvider;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Downloads an update APK into the app cache, compares its signing certificate with the
 * installed app and opens the Android installer.
 *
 * Android refuses to install an APK signed with another key over the installed app. The
 * comparison here lets the screen tell the user to uninstall the old app first, instead of
 * letting it fail with a vague "App not installed" message in the system installer.
 */
@CapacitorPlugin(name = "AppUpdate")
public class AppUpdatePlugin extends Plugin {

    private static final String APK_NAME = "gomrok-update.apk";
    private static final int MAX_REDIRECTS = 5;
    private final ExecutorService executor = Executors.newSingleThreadExecutor();

    @PluginMethod
    public void downloadAndCheck(PluginCall call) {
        String url = call.getString("url");
        if (url == null || url.trim().isEmpty()) {
            call.reject("نشانی دانلود بروزرسانی مشخص نیست.");
            return;
        }
        final Context context = getContext();
        executor.execute(() -> {
            try {
                File file = download(context, url.trim());
                String apkPath = file.getAbsolutePath();
                PackageManager pm = context.getPackageManager();
                int flags = Build.VERSION.SDK_INT >= 28
                    ? PackageManager.GET_SIGNING_CERTIFICATES
                    : PackageManager.GET_SIGNATURES;
                PackageInfo current = pm.getPackageInfo(context.getPackageName(), flags);
                PackageInfo archive = pm.getPackageArchiveInfo(apkPath, flags);
                if (archive == null) {
                    call.reject("فایل دانلودشده یک برنامهٔ معتبر اندروید نیست. دوباره تلاش کنید.");
                    return;
                }
                Set<String> currentSigners = signerHashes(current);
                Set<String> archiveSigners = signerHashes(archive);
                boolean sameSignature = !currentSigners.isEmpty() && currentSigners.equals(archiveSigners);
                JSObject result = new JSObject();
                result.put("path", apkPath);
                result.put("sameSignature", sameSignature);
                result.put("versionName", archive.versionName == null ? "" : archive.versionName);
                call.resolve(result);
            } catch (Exception error) {
                call.reject("دانلود بروزرسانی انجام نشد: " + describe(error));
            }
        });
    }

    @PluginMethod
    public void install(PluginCall call) {
        String path = call.getString("path");
        if (path == null || path.isEmpty()) {
            call.reject("فایل بروزرسانی پیدا نشد؛ دوباره دانلود کنید.");
            return;
        }
        File file = new File(path);
        if (!file.exists()) {
            call.reject("فایل بروزرسانی پیدا نشد؛ دوباره دانلود کنید.");
            return;
        }
        try {
            Context context = getContext();
            // Android 8 and newer asks the user once to allow installs from this app.
            if (Build.VERSION.SDK_INT >= 26 && !context.getPackageManager().canRequestPackageInstalls()) {
                Intent settings = new Intent(
                    Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + context.getPackageName()));
                settings.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                context.startActivity(settings);
                JSObject result = new JSObject();
                result.put("needsPermission", true);
                call.resolve(result);
                return;
            }
            Uri apkUri = FileProvider.getUriForFile(context, context.getPackageName() + ".fileprovider", file);
            Intent intent = new Intent(Intent.ACTION_VIEW);
            intent.setDataAndType(apkUri, "application/vnd.android.package-archive");
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            context.startActivity(intent);
            JSObject result = new JSObject();
            result.put("needsPermission", false);
            call.resolve(result);
        } catch (Exception error) {
            call.reject("باز کردن پنجرهٔ نصب انجام نشد: " + describe(error));
        }
    }

    private static String describe(Exception error) {
        String message = error.getMessage();
        return message == null || message.isEmpty() ? error.getClass().getSimpleName() : message;
    }

    /** Downloads the APK to the app cache, following redirects (GitHub sends the file to another host). */
    private File download(Context context, String url) throws IOException {
        File dir = new File(context.getCacheDir(), "update");
        if (!dir.exists() && !dir.mkdirs()) throw new IOException("ساخت پوشهٔ دانلود ممکن نشد.");
        File target = new File(dir, APK_NAME);
        String currentUrl = url;
        for (int i = 0; i <= MAX_REDIRECTS; i++) {
            HttpURLConnection connection = (HttpURLConnection) new URL(currentUrl).openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(60000);
            connection.setRequestProperty("User-Agent", "GomrokManagement-Android");
            try {
                int code = connection.getResponseCode();
                if (code == 301 || code == 302 || code == 303 || code == 307 || code == 308) {
                    String location = connection.getHeaderField("Location");
                    if (location == null || location.isEmpty()) throw new IOException("پاسخ تغییر مسیر سرور ناقص بود.");
                    currentUrl = new URL(new URL(currentUrl), location).toString();
                    continue;
                }
                if (code != 200) throw new IOException("سرور دانلود پاسخ " + code + " داد.");
                try (InputStream input = connection.getInputStream();
                     FileOutputStream output = new FileOutputStream(target)) {
                    byte[] buffer = new byte[16 * 1024];
                    int read;
                    while ((read = input.read(buffer)) != -1) output.write(buffer, 0, read);
                }
                return target;
            } finally {
                connection.disconnect();
            }
        }
        throw new IOException("تعداد تغییر مسیرهای دانلود بیش از حد بود.");
    }

    private static Set<String> signerHashes(PackageInfo info) throws Exception {
        Set<String> hashes = new HashSet<>();
        if (info == null) return hashes;
        Signature[] signatures;
        if (Build.VERSION.SDK_INT >= 28) {
            SigningInfo signingInfo = info.signingInfo;
            if (signingInfo == null) return hashes;
            signatures = signingInfo.hasMultipleSigners()
                ? signingInfo.getApkContentsSigners()
                : signingInfo.getSigningCertificateHistory();
        } else {
            @SuppressWarnings("deprecation")
            Signature[] legacy = info.signatures;
            signatures = legacy;
        }
        if (signatures == null) return hashes;
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        for (Signature signature : signatures) {
            byte[] bytes = digest.digest(signature.toByteArray());
            StringBuilder hex = new StringBuilder(bytes.length * 2);
            for (byte value : bytes) hex.append(String.format("%02x", value));
            hashes.add(hex.toString());
        }
        return hashes;
    }
}
