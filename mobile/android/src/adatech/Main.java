package adatech;

import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

/** The app's own pages, served by the user's computer. This side only asks for the computer's address. */
public class Main extends Activity {
    private static final int PICK = 1;
    private FrameLayout root;
    private WebView web;
    private View connect, film;
    private EditText address;
    private TextView note;
    private String home = "";
    private boolean failed;
    private ValueCallback<Uri[]> waiting;
    private WebChromeClient.CustomViewCallback filmDone;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#0c0e15"));
        root.setOnApplyWindowInsetsListener((v, in) -> {            // keep clear of the clock, the buttons and the keyboard
            if (film != null) v.setPadding(0, 0, 0, 0);
            else if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets i = in.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
                v.setPadding(i.left, i.top, i.right, i.bottom);
            } else v.setPadding(in.getSystemWindowInsetLeft(), in.getSystemWindowInsetTop(), in.getSystemWindowInsetRight(), in.getSystemWindowInsetBottom());
            return in;
        });
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0c0e15"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        web.setWebViewClient(new Pages());
        web.setWebChromeClient(new Extras());
        web.setDownloadListener((url, agent, disposition, type, size) -> save(url, disposition, type));
        root.addView(web);
        connect = connectView();
        root.addView(connect);
        setContentView(root);
        home = getPreferences(MODE_PRIVATE).getString("home", "");
        address.setText(home);
        if (home.isEmpty()) ask(""); else open();
    }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private View connectView() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding(dp(28), dp(28), dp(28), dp(28));
        box.setBackgroundColor(Color.parseColor("#0c0e15"));
        ImageView icon = new ImageView(this);
        icon.setImageResource(getResources().getIdentifier("icon", "mipmap", getPackageName()));
        box.addView(icon, new LinearLayout.LayoutParams(dp(84), dp(84)));
        box.addView(text("Adatech AI Gen", 24, "#e9ebf3", true));
        box.addView(text("On your computer, open Adatech AI Gen, go to Settings and turn on phone access. Then type the address shown there.", 15, "#949ab1", false));
        address = new EditText(this);
        address.setHint("192.168.1.20:8791");
        address.setSingleLine(true);
        address.setTextColor(Color.parseColor("#e9ebf3"));
        address.setHintTextColor(Color.parseColor("#7b829b"));
        address.setInputType(EditorInfo.TYPE_CLASS_TEXT | EditorInfo.TYPE_TEXT_VARIATION_URI);
        address.setImeOptions(EditorInfo.IME_ACTION_GO);
        address.setPadding(dp(14), dp(13), dp(14), dp(13));
        address.setBackground(shape("#0f121b", "#262c3e"));
        address.setOnEditorActionListener((v, a, e) -> { connect(); return true; });
        LinearLayout.LayoutParams wide = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        wide.topMargin = dp(18);
        box.addView(address, wide);
        Button go = new Button(this);
        go.setText("Connect");
        go.setAllCaps(false);
        go.setTextSize(16);
        go.setTextColor(Color.WHITE);
        go.setBackground(shape("#7c5cff", "#7c5cff"));
        go.setOnClickListener(v -> connect());
        LinearLayout.LayoutParams under = new LinearLayout.LayoutParams(wide);
        under.topMargin = dp(12);
        box.addView(go, under);
        note = text("", 14, "#ff6b60", false);
        note.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        box.addView(note);
        return box;
    }

    private TextView text(String t, int size, String color, boolean bold) {
        TextView v = new TextView(this);
        v.setText(t);
        v.setTextSize(size);
        v.setTextColor(Color.parseColor(color));
        v.setGravity(Gravity.CENTER);
        v.setPadding(0, dp(12), 0, 0);
        if (bold) v.setTypeface(null, android.graphics.Typeface.BOLD);
        return v;
    }

    private GradientDrawable shape(String fill, String line) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(Color.parseColor(fill));
        d.setStroke(dp(1), Color.parseColor(line));
        d.setCornerRadius(dp(10));
        return d;
    }

    private void ask(String why) {
        note.setText(why);
        connect.setVisibility(View.VISIBLE);
        web.setVisibility(View.INVISIBLE);
    }

    private void connect() {
        String t = address.getText().toString().trim();
        if (!t.matches("(?i)https?://.*")) t = "http://" + t;
        Uri u = Uri.parse(t);
        if (u.getHost() == null || u.getHost().isEmpty()) { ask("Type the address, for example 192.168.1.20:8791"); return; }
        boolean plain = "http".equalsIgnoreCase(u.getScheme());
        home = u.getScheme().toLowerCase() + "://" + u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : plain ? ":8791" : "");
        getPreferences(MODE_PRIVATE).edit().putString("home", home).apply();
        open();
    }

    private void open() {
        failed = false;
        note.setText("");
        web.loadUrl(home + "/");
    }

    private boolean ours(Uri u) { return u.toString().startsWith(home + "/"); }

    private class Pages extends WebViewClient {
        @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            if (ours(r.getUrl())) return false;
            String way = r.getUrl().getScheme();
            if ("http".equals(way) || "https".equals(way))
                try { startActivity(new Intent(Intent.ACTION_VIEW, r.getUrl())); } catch (ActivityNotFoundException e) { /* no browser */ }
            return true;
        }
        @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (!r.isForMainFrame()) return;
            failed = true;
            ask("The computer can't be reached. Check that Adatech AI Gen is open there and that both are on the same Wi-Fi.");
        }
        @Override public void onPageFinished(WebView v, String url) {
            if (failed || home.isEmpty()) return;
            connect.setVisibility(View.GONE);
            web.setVisibility(View.VISIBLE);
            CookieManager.getInstance().flush();
        }
    }

    private class Extras extends WebChromeClient {
        @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> back, FileChooserParams p) {
            if (waiting != null) waiting.onReceiveValue(null);
            waiting = back;
            try { startActivityForResult(p.createIntent(), PICK); }
            catch (ActivityNotFoundException e) { waiting = null; return false; }
            return true;
        }
        @Override public void onShowCustomView(View v, CustomViewCallback done) {
            film = v;
            filmDone = done;
            root.addView(v, new FrameLayout.LayoutParams(-1, -1));
            root.requestApplyInsets();
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
        @Override public void onHideCustomView() {
            if (film == null) return;
            root.removeView(film);
            film = null;
            filmDone.onCustomViewHidden();
            root.requestApplyInsets();
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        if (code != PICK || waiting == null) return;
        waiting.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
        waiting = null;
    }

    private void save(String url, String disposition, String type) {
        if (!ours(Uri.parse(url))) return;
        if (Build.VERSION.SDK_INT < 29 && checkSelfPermission("android.permission.WRITE_EXTERNAL_STORAGE") != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{"android.permission.WRITE_EXTERNAL_STORAGE"}, 2);
            Toast.makeText(this, "Allow it, then press Save again", Toast.LENGTH_LONG).show();
            return;
        }
        String name = URLUtil.guessFileName(url, disposition, type);
        DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
        r.addRequestHeader("Cookie", CookieManager.getInstance().getCookie(url));
        r.setTitle(name);
        r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
        r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
        ((DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE)).enqueue(r);
        Toast.makeText(this, "Saving " + name + " to Downloads", Toast.LENGTH_LONG).show();
    }

    @SuppressWarnings("deprecation") @Override public void onBackPressed() {
        if (film != null) { new Extras().onHideCustomView(); return; }
        if (connect.getVisibility() == View.VISIBLE) { super.onBackPressed(); return; }
        address.setText(home);
        ask("Press back again to leave, or type another address.");
    }
}
