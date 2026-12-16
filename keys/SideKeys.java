package io.github.sep1107.s1keys;

import android.app.Service;
import android.content.Intent;
import android.media.AudioManager;
import android.os.*;
import android.util.Log;
import java.io.*;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** No network, microphone or storage permissions. No commands accepted over Binder. */
public final class SideKeys extends Service {
    private static final String TAG = "S1Keys";
    private static final ExecutorService queue = Executors.newSingleThreadExecutor();
    private volatile Lease current;
    private static final class Lease {
        volatile OutputStream signal;
        void release() {
            if (signal != null) try { signal.close(); } catch (IOException ignored) {}
        }
    }

    private final Messenger api = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        if (message.what != 1 || message.replyTo == null || current != null) return true;
        String caller = getPackageManager().getNameForUid(message.sendingUid);
        if (!"io.github.sep1107.s1voice".equals(caller)) return true;
        Lease lease = new Lease();
        current = lease;
        Messenger reply = message.replyTo;
        queue.execute(() -> acquire(lease, reply));
        return true;
    }));

    @Override public IBinder onBind(Intent intent) { return api.getBinder(); }
    @Override public boolean onUnbind(Intent intent) { release(); return false; }
    @Override public void onDestroy() { release(); super.onDestroy(); }
    private void release() {
        Lease old = current;
        current = null;
        if (old != null) old.release();
    }

    private boolean idle() {
        return getSystemService(AudioManager.class).getActiveRecordingConfigurations().isEmpty()
            && getSystemService(PowerManager.class).isInteractive();
    }

    private void notify(Messenger reply, String result) throws RemoteException {
        Log.i(TAG, result);
        Message m = Message.obtain(null, 2);
        m.getData().putString("status", result);
        reply.send(m);
    }

    private void acquire(Lease lease, Messenger reply) {
        if (current != lease) return;
        try (InputStream asset = getAssets().open("keys.sh")) {
            if (!idle()) { notify(reply, "BUSY"); return; }
            ByteArrayOutputStream data = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = asset.read(buf)) != -1) data.write(buf, 0, n);
            ProcessBuilder pb = new ProcessBuilder("/sbin/su", "-c", data.toString("UTF-8"));
            java.lang.Process p = pb.redirectErrorStream(true).start();
            lease.signal = p.getOutputStream();
            if (current != lease) lease.release();
            boolean taken = false, reported = false;
            try (BufferedReader lines = new BufferedReader(new InputStreamReader(p.getInputStream()))) {
                String line;
                while ((line = lines.readLine()) != null) {
                    if ("CHECKED".equals(line)) {
                        if (current != lease) { lease.release(); continue; }
                        if (!idle()) { notify(reply, "BUSY"); lease.release(); return; }
                        lease.signal.write("take\n".getBytes("US-ASCII"));
                        lease.signal.flush();
                    } else if (line.matches("TAKEN|DENIED|HOME|BACKGROUND|UNSUPPORTED|FAILED|BUSY")) {
                        reported = true;
                        taken = "TAKEN".equals(line);
                        if (current == lease) notify(reply, line);
                    }
                }
            }
            p.waitFor();
            if (taken) Log.i(TAG, "released");
            if (current == lease && (taken || !reported)) notify(reply, "DENIED");
        } catch (Exception e) {
            if (current == lease) {
                try { notify(reply, "FAILED"); } catch (RemoteException ignored) {}
            }
        } finally { lease.release(); }
    }
}
