package cn.research.companion;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

public final class MainActivity extends Activity {
    private static final String PORTAL = "https://applemac-mini.tail2b9406.ts.net:10000";
    private final ExecutorService network = Executors.newSingleThreadExecutor();
    private TextView status;
    private Button retry;

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setBackgroundColor(Color.rgb(248, 250, 249));
        layout.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(dp(24), insets.getSystemWindowInsetTop() + dp(32),
                    dp(24), insets.getSystemWindowInsetBottom());
            return insets;
        });
        TextView title = new TextView(this);
        title.setText("科研工作台");
        title.setTextSize(30);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        title.setTextColor(Color.rgb(22, 54, 75));
        layout.addView(title);
        status = new TextView(this);
        status.setTextSize(16);
        status.setPadding(0, dp(16), 0, dp(24));
        layout.addView(status);
        button(layout, "任务与审批", v -> open("/command-center"));
        button(layout, "项目门户", v -> open("/projects"));
        retry = button(layout, "检查连接", v -> checkConnection());
        setContentView(layout);
    }

    private Button button(LinearLayout layout, String label, View.OnClickListener action) {
        Button button = new Button(this);
        button.setText(label);
        button.setOnClickListener(action);
        layout.addView(button);
        return button;
    }

    @Override protected void onStart() {
        super.onStart();
        checkConnection();
    }

    private void checkConnection() {
        if (!retry.isEnabled()) return;
        retry.setEnabled(false);
        status.setText("正在连接 Mac mini…");
        network.execute(() -> {
            HttpURLConnection connection = null;
            boolean ready = false;
            try {
                connection = (HttpURLConnection) new URL(PORTAL + "/health").openConnection();
                connection.setConnectTimeout(4500);
                connection.setReadTimeout(4500);
                connection.setInstanceFollowRedirects(false);
                if (connection.getResponseCode() == 200) {
                    try (java.util.Scanner reader = new java.util.Scanner(connection.getInputStream(), "UTF-8")) {
                        reader.useDelimiter("\\A");
                        JSONObject result = new JSONObject(reader.next());
                        ready = "ok".equals(result.optString("status")) && result.optInt("port") == 3021;
                    }
                }
            } catch (Exception ignored) {
                // The same recovery applies to DNS, TLS and unavailable backends.
            } finally {
                if (connection != null) connection.disconnect();
            }
            final boolean online = ready;
            runOnUiThread(() -> {
                if (isDestroyed() || isFinishing()) return;
                status.setText(online ? "Mac mini 已连接" : "暂时连不上 Mac mini。请连接 Tailscale 后重试。");
                retry.setEnabled(true);
            });
        });
    }

    private void open(String path) {
        // Browsers supporting Custom Tabs share their login, file picker and downloads.
        Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(PORTAL + path));
        Bundle extras = new Bundle();
        extras.putBinder("android.support.customtabs.extra.SESSION", null);
        intent.putExtras(extras);
        intent.putExtra("android.support.customtabs.extra.TOOLBAR_COLOR", Color.rgb(22, 54, 75));
        try {
            startActivity(intent);
        } catch (ActivityNotFoundException ignored) {
            status.setText("请先启用 Android 浏览器，再打开工作台。");
        }
    }

    @Override protected void onDestroy() {
        network.shutdownNow();
        super.onDestroy();
    }
}
