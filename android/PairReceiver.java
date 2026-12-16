package io.github.sep1107.s1voice;

import android.content.*;
import android.util.AtomicFile;
import android.util.Log;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;

/** Only adb shell / privileged senders with DUMP can trigger a pairing. */
public final class PairReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) {
        String nonce = intent.getStringExtra("nonce");
        if (nonce == null || !nonce.matches("[0-9a-f]{48}")) return;
        PendingResult result = goAsync();
        new Thread(() -> {
            try (Socket s = new Socket()) {
                s.connect(new InetSocketAddress("127.0.0.1", 28762), 2000);
                s.setSoTimeout(3500);
                s.getOutputStream().write((nonce + "\n").getBytes(StandardCharsets.US_ASCII));
                String json = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8)).readLine();
                JSONObject cfg = new JSONObject(json);
                if (cfg.getString("token").length() != 64 || (cfg.getJSONArray("hosts").length() == 0
                        && !"remote".equals(Routes.kind(cfg.optString("remote"))))) return;
                AtomicFile settings = new AtomicFile(new File(context.getFilesDir(), "pair.json"));
                FileOutputStream out = settings.startWrite();
                try {
                    out.write(json.getBytes(StandardCharsets.UTF_8));
                    settings.finishWrite(out);
                } catch (IOException e) { settings.failWrite(out); throw e; }
                s.getOutputStream().write("paired\n".getBytes(StandardCharsets.US_ASCII));
                Log.i("S1Voice", "paired");
            } catch (Exception e) {
                Log.w("S1Voice", "pairing failed");
            } finally { result.finish(); }
        }, "s1-pair").start();
    }
}
