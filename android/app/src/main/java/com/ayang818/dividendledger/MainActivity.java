package com.ayang818.dividendledger;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.ContentValues;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/**
 * 股息簿 Android 壳：用 Chaquopy 启动本机 Python 服务，再由 WebView 加载页面。
 */
public class MainActivity extends Activity {
    private static final String TAG = "DividendLedger";
    private static final int REQ_FILE_CHOOSER = 1001;
    private static final int DEFAULT_PORT = 8000;

    private WebView webView;
    private LinearLayout loadingView;
    private ProgressBar loadingBar;
    private TextView loadingText;
    private ValueCallback<Uri[]> filePathCallback;
    private int serverPort = DEFAULT_PORT;
    private boolean backendReady = false;
    private boolean backendStarting = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setupWindow();
        buildViews();
        startBackend();
    }

    private void setupWindow() {
        Window window = getWindow();
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        window.setStatusBarColor(Color.parseColor("#f3f0e7"));
        window.setNavigationBarColor(Color.parseColor("#123c2f"));
        window.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void buildViews() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#f3f0e7"));

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#f3f0e7"));
        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        loadingView = new LinearLayout(this);
        loadingView.setOrientation(LinearLayout.VERTICAL);
        loadingView.setGravity(Gravity.CENTER);
        loadingView.setBackgroundColor(Color.parseColor("#f3f0e7"));
        loadingView.setPadding(dp(32), dp(32), dp(32), dp(32));

        loadingBar = new ProgressBar(this);
        LinearLayout.LayoutParams barParams = new LinearLayout.LayoutParams(dp(36), dp(36));
        loadingView.addView(loadingBar, barParams);

        loadingText = new TextView(this);
        loadingText.setText("股息簿\n正在启动本地服务…");
        loadingText.setTextSize(15);
        loadingText.setTextColor(Color.parseColor("#43524b"));
        loadingText.setGravity(Gravity.CENTER);
        loadingText.setLineSpacing(dp(4), 1f);
        LinearLayout.LayoutParams textParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        textParams.topMargin = dp(16);
        loadingView.addView(loadingText, textParams);

        root.addView(loadingView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        setContentView(root);

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setTextZoom(100);
        settings.setMediaPlaybackRequiresUserGesture(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);
        settings.setUserAgentString(settings.getUserAgentString() + " DividendLedgerAndroid/" + appVersionName());

        webView.addJavascriptInterface(new BackupBridge(), "DividendAndroid");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String host = uri.getHost();
                if ("127.0.0.1".equals(host) || "localhost".equals(host)) {
                    return false;
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (Exception e) {
                    Log.w(TAG, "无法打开外部链接: " + uri, e);
                }
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (url != null && url.startsWith("http://127.0.0.1:" + serverPort)) {
                    loadingView.setVisibility(View.GONE);
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                try {
                    startActivityForResult(intent, REQ_FILE_CHOOSER);
                    return true;
                } catch (Exception e) {
                    Log.e(TAG, "无法打开文件选择器", e);
                    filePathCallback = null;
                    callback.onReceiveValue(null);
                    return false;
                }
            }

            @Override
            public boolean onConsoleMessage(ConsoleMessage message) {
                Log.d(TAG, message.message() + " @" + message.lineNumber());
                return true;
            }
        });
    }

    private String appVersionName() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception e) {
            return "1.0";
        }
    }

    private void startBackend() {
        if (backendStarting || backendReady) {
            return;
        }
        backendStarting = true;
        loadingBar.setVisibility(View.VISIBLE);
        loadingText.setText("股息簿\n正在启动本地服务…");
        loadingView.setOnClickListener(null);
        loadingView.setVisibility(View.VISIBLE);

        new Thread(() -> {
            try {
                File cacheDir = new File(getFilesDir(), "server-cache");
                if (!cacheDir.exists()) {
                    cacheDir.mkdirs();
                }
                if (!Python.isStarted()) {
                    Python.start(new AndroidPlatform(getApplicationContext()));
                }
                PyObject boot = Python.getInstance().getModule("android_boot");

                int port = Integer.parseInt(
                        boot.callAttr("start_server", DEFAULT_PORT, cacheDir.getAbsolutePath()).toString());
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) {
                        return;
                    }
                    serverPort = port;
                    backendReady = true;
                    backendStarting = false;
                    Log.i(TAG, "本地服务已启动: http://127.0.0.1:" + port);
                    webView.loadUrl("http://127.0.0.1:" + port + "/");
                });
            } catch (Throwable error) {
                Log.e(TAG, "启动本地服务失败", error);
                runOnUiThread(() -> showStartupError(error));
            }
        }, "dividend-python").start();
    }

    private void showStartupError(Throwable error) {
        if (isFinishing() || isDestroyed()) {
            return;
        }
        backendStarting = false;
        backendReady = false;
        loadingBar.setVisibility(View.GONE);
        String detail = error.getMessage() != null ? error.getMessage() : error.toString();
        loadingText.setText("启动失败：" + detail + "\n\n点击此处重试");
        loadingView.setOnClickListener(v -> startBackend());
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_FILE_CHOOSER) {
            if (filePathCallback == null) {
                return;
            }
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null && data.getData() != null) {
                Uri uri = data.getData();
                try {
                    getContentResolver().takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION);
                } catch (Exception ignored) {
                    // 部分文件管理器不提供持久化权限，WebView 仍可在本次会话读取
                }
                results = new Uri[]{uri};
            }
            filePathCallback.onReceiveValue(results);
            filePathCallback = null;
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onBackPressed() {
        if (filePathCallback != null) {
            filePathCallback.onReceiveValue(null);
            filePathCallback = null;
            return;
        }
        if (webView != null && backendReady) {
            webView.evaluateJavascript(
                    "(function(){try{return window.__androidBack ? !!window.__androidBack() : false;}catch(e){return false;}})()",
                    value -> {
                        if (!"true".equals(value)) {
                            finish();
                        }
                    });
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.destroy();
            webView = null;
        }
        if (backendReady) {
            backendReady = false;
            new Thread(() -> {
                try {
                    Python.getInstance().getModule("android_boot").callAttr("stop_server");
                } catch (Throwable ignored) {
                    // 进程退出时由系统回收
                }
            }, "dividend-python-stop").start();
        }
        super.onDestroy();
    }

    /** 供前端 JS 调用的原生桥接：保存持仓备份到「下载」目录。 */
    private class BackupBridge {
        @JavascriptInterface
        public String saveBackup(String filename, String content) {
            String safeName = filename == null ? "dividend-backup.json"
                    : filename.replaceAll("[\\\\/:*?\"<>|]", "_");
            byte[] bytes = (content == null ? "" : content).getBytes(StandardCharsets.UTF_8);
            try {
                if (Build.VERSION.SDK_INT >= 29) {
                    ContentValues values = new ContentValues();
                    values.put(MediaStore.Downloads.DISPLAY_NAME, safeName);
                    values.put(MediaStore.Downloads.MIME_TYPE, "application/json");
                    values.put(MediaStore.Downloads.RELATIVE_PATH,
                            Environment.DIRECTORY_DOWNLOADS + "/DividendLedger");
                    Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                    if (uri == null) {
                        throw new IOException("无法创建下载文件");
                    }
                    try (OutputStream out = getContentResolver().openOutputStream(uri)) {
                        if (out == null) {
                            throw new IOException("无法写入下载文件");
                        }
                        out.write(bytes);
                    }
                    return "下载/DividendLedger/" + safeName;
                }
                File dir = new File(getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "DividendLedger");
                if (!dir.exists() && !dir.mkdirs()) {
                    throw new IOException("无法创建备份目录");
                }
                File target = new File(dir, safeName);
                try (FileOutputStream out = new FileOutputStream(target)) {
                    out.write(bytes);
                }
                return target.getAbsolutePath();
            } catch (Exception e) {
                Log.e(TAG, "保存备份失败", e);
                return "";
            }
        }
    }
}
