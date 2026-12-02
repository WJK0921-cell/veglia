// Veglia · foreground poll service. Copyright (c) 2026 Evelyn & River — CC BY-NC-SA 4.0.
package dev.veglia.companion;

import android.app.ActivityManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ComponentName;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;

import org.json.JSONObject;

import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Map;

public class CompanionService extends Service {
    private static final String CHANNEL_ID = "veglia_companion";
    private static final String MSG_CHANNEL_ID = "veglia_messages";
    private static final int NOTIFICATION_ID = 1;
    private static final int MSG_NOTIFICATION_ID = 42;
    private static volatile boolean running = false;

    private String serverUrl;
    private String token;
    // Package of the app your AI lives in. Empty = summoning is off, and the
    // server can shout all it likes without anything happening on this phone.
    private String homePackage;
    private Handler pollHandler;
    private HandlerThread pollThread;

    public static boolean isRunning() {
        return running;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        createNotificationChannel();
        Notification notification = buildNotification();
        startForeground(NOTIFICATION_ID, notification);

        if (intent != null) {
            serverUrl = intent.getStringExtra("server_url");
            token = intent.getStringExtra("token");
            homePackage = intent.getStringExtra("home_package");
        }
        // On STICKY restart the intent is null: heal from saved config instead of dying.
        if (serverUrl == null || token == null) {
            SharedPreferences prefs = getSharedPreferences("veglia_companion", MODE_PRIVATE);
            serverUrl = prefs.getString("server_url", null);
            token = prefs.getString("token", null);
        }
        if (homePackage == null) {
            homePackage = getSharedPreferences("veglia_companion", MODE_PRIVATE)
                    .getString("home_package", "");
        }
        if (serverUrl == null || token == null || serverUrl.isEmpty() || token.isEmpty()) {
            stopSelf();
            return START_NOT_STICKY;
        }

        if (!running) {
            running = true;
            startPolling();
        }

        return START_STICKY;
    }

    private void startPolling() {
        pollThread = new HandlerThread("PollThread");
        pollThread.start();
        pollHandler = new Handler(pollThread.getLooper());
        pollHandler.post(this::pollLoop);
    }

    private void pollLoop() {
        if (!running) return;
        try {
            JSONObject cmd = pollServer();
            if (cmd == null) {
                // {"command": null} — nothing queued
            } else {
                String action = cmd.optString("action", null);
                if ("peek".equals(action)) {
                    ScreenshotService ss = ScreenshotService.getInstance();
                    if (ss != null) {
                        ss.doScreenshot(serverUrl, token);
                    }
                } else if ("summon".equals(action)) {
                    summonHome();
                } else if ("message".equals(action)) {
                    String text = cmd.optString("text", "").trim();
                    if (!text.isEmpty()) {
                        showMessageNotification(text);
                    }
                }
            }
        } catch (Exception e) {
        }
        if (running) {
            pollHandler.postDelayed(this::pollLoop, 3000);
        }
    }

    /** Bring the app your AI lives in back to the front of the screen.
     *
     *  Try moving the existing task forward first: she may have been halfway
     *  through typing something, and a cold start would throw that away. Be
     *  aware that since API 21 getRunningTasks() only reports the caller's own
     *  tasks, so on any modern phone this loop finds nothing and the launcher
     *  intent below is what actually fires. It is kept because it costs one
     *  cheap call and does the kinder thing wherever it still works.
     */
    private void summonHome() {
        if (homePackage == null || homePackage.isEmpty()) return;
        try {
            ActivityManager am = (ActivityManager) getSystemService(ACTIVITY_SERVICE);
            if (am != null) {
                for (ActivityManager.RunningTaskInfo task : am.getRunningTasks(100)) {
                    ComponentName base = task.baseActivity;
                    ComponentName top = task.topActivity;
                    boolean isHome = (base != null && homePackage.equals(base.getPackageName()))
                            || (top != null && homePackage.equals(top.getPackageName()));
                    if (isHome) {
                        am.moveTaskToFront(task.id, ActivityManager.MOVE_TASK_WITH_HOME);
                        return;
                    }
                }
            }

            Intent launch = getPackageManager().getLaunchIntentForPackage(homePackage);
            if (launch != null) {
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                        | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT
                        | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);
                startActivity(launch);
            }
        } catch (Exception ignored) {
            // Some vendor ROMs (MIUI, ColorOS, Funtouch…) refuse background
            // activity starts unless "display pop-up windows while running in
            // the background" is granted by hand. Swallow it: the poll loop
            // must survive even when this one call is denied.
        }
    }

    private JSONObject pollServer() throws Exception {
        String urlStr = serverUrl + "/phone/poll?token=" + token;
        HttpURLConnection conn = (HttpURLConnection) new URL(urlStr).openConnection();
        conn.setConnectTimeout(10000);
        conn.setReadTimeout(15000);
        conn.setRequestMethod("GET");
        try {
            int code = conn.getResponseCode();
            if (code == 200) {
                java.io.InputStream is = conn.getInputStream();
                java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
                byte[] buf = new byte[1024];
                int n;
                while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
                String body = new String(bos.toByteArray(), "UTF-8");
                JSONObject json = new JSONObject(body);
                // Server response is now the raw command dict:
                //   {"action":"message","text":"..."}   or {"action":"peek"}   or null wrapper
                if (json.has("action")) {
                    return json;
                }
                // Back-compat: server might still wrap {"command": {...}}
                Object maybeCmd = json.opt("command");
                if (maybeCmd instanceof JSONObject) {
                    return (JSONObject) maybeCmd;
                }
                return null;
            }
            return null;
        } finally {
            conn.disconnect();
        }
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL_ID, "Veglia Service",
                    NotificationManager.IMPORTANCE_LOW);
            channel.setDescription("keeps the connection alive");
            NotificationManager nm = getSystemService(NotificationManager.class);
            nm.createNotificationChannel(channel);
            // Separate channel for proactive messages — user can mute the
            // low-priority foreground channel without missing AI notifications.
            NotificationChannel msg = new NotificationChannel(
                    MSG_CHANNEL_ID, "Veglia Messages",
                    NotificationManager.IMPORTANCE_HIGH);
            msg.setDescription("messages from your AI companion");
            msg.enableLights(true);
            msg.enableVibration(true);
            nm.createNotificationChannel(msg);
        }
    }

    /** Show a high-priority system notification — the AI is actively reaching out. */
    private void showMessageNotification(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        Intent openIntent = new Intent(this, MainActivity.class);
        openIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        PendingIntent pi = PendingIntent.getActivity(this, 0, openIntent, flags);
        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            builder = new Notification.Builder(this, MSG_CHANNEL_ID);
        } else {
            builder = new Notification.Builder(this);
        }
        Notification n = builder
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle("Veglia")
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setContentIntent(pi)
                .setAutoCancel(true)
                .setPriority(Notification.PRIORITY_HIGH)
                .build();
        nm.notify(MSG_NOTIFICATION_ID, n);
    }

    private Notification buildNotification() {
        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            builder = new Notification.Builder(this, CHANNEL_ID);
        } else {
            builder = new Notification.Builder(this);
        }
        return builder
                .setContentTitle("Veglia")
                .setContentText("connected")
                .setSmallIcon(android.R.drawable.ic_menu_compass)
                .setOngoing(true)
                .build();
    }

    @Override
    public void onDestroy() {
        running = false;
        if (pollThread != null) {
            pollThread.quitSafely();
        }
        super.onDestroy();
    }
}
