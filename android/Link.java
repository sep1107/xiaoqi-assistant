package io.github.sep1107.s1voice;

import android.util.Base64;
import org.json.*;
import java.net.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicLong;
import java.io.*;
import java.security.*;
import java.security.cert.CertificateFactory;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.*;

/** One authenticated stream. Drop all queued work on disconnect. */
final class Link {
    interface Listener {
        void message(JSONObject obj);
        void offline(String reason);
        void whenIdle(Runnable switchLink);
    }
    private final File config;
    private final Listener listener;
    private volatile SSLSocket socket;
    private volatile boolean closed;
    private volatile BlockingQueue<String> outbound;
    private final AtomicLong activity = new AtomicLong();
    private List<String> learned = Collections.emptyList();
    private final Thread worker;

    Link(File config, Listener listener) {
        this.config = config;
        this.listener = listener;
        worker = new Thread(this::run, "s1-link");
        worker.start();
    }

    boolean send(String type, String value) {
        return send(type, value, 0, "", "", null);
    }

    boolean sendDraft(String value, int number, String text) {
        return send("send", value, number, "", "", text);
    }

    boolean send(String type, String value, int number, String before, String known) {
        return send(type, value, number, before, known, null);
    }

    private boolean send(String type, String value, int number, String before, String known, String text) {
        BlockingQueue<String> q = outbound;
        if (q == null) return false;
        if (!"history".equals(type) && !"center".equals(type) && !"detail".equals(type))
            activity.incrementAndGet();
        try {
            JSONObject packet = new JSONObject().put("type", type).put("value", value);
            if (number != 0) packet.put("number", number);
            if (!before.isEmpty()) packet.put("before", before);
            if (!known.isEmpty()) packet.put("known", known);
            if (text != null) packet.put("text", text);
            if (q.offer(packet.toString())) return true;
        } catch (JSONException ignored) {}
        asyncDisconnect(socket);
        return false;
    }

    private static List<String> addresses(JSONArray hosts) {
        List<String> result = new ArrayList<>();
        if (hosts != null) {
            for (int i=0; i<hosts.length(); i++) result.add(hosts.optString(i));
        }
        return result;
    }

    private void learnLan(JSONObject packet, List<String> paired) {
        JSONArray lan = packet.optJSONArray("lan");
        if (lan == null || paired.isEmpty()) return;
        List<String> latest = addresses(lan);
        if (!learned.equals(latest)) {
            learned = latest;
            activity.incrementAndGet();  // Invalidate a probe of a previous DHCP address.
        }
    }

    private void run() {
        while (!closed) {
            try {
                JSONObject settings;
                try (BufferedReader r = new BufferedReader(new FileReader(config))) {
                    settings = new JSONObject(r.readLine());
                }
                byte[] der = Base64.decode(settings.getString("cert"), Base64.DEFAULT);
                KeyStore pins = KeyStore.getInstance(KeyStore.getDefaultType());
                pins.load(null);
                pins.setCertificateEntry("mac", CertificateFactory.getInstance("X.509")
                    .generateCertificate(new ByteArrayInputStream(der)));
                TrustManagerFactory tm = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
                tm.init(pins);
                SSLContext ctx = SSLContext.getInstance("TLS");
                ctx.init(null, tm.getTrustManagers(), null);
                SSLSocketFactory factory = ctx.getSocketFactory();
                List<String> paired = addresses(settings.getJSONArray("hosts"));
                String remote = settings.optString("remote"), token = settings.getString("token");
                if (paired.isEmpty()) learned = Collections.emptyList();
                for (String host : Routes.ordered(learned, paired, remote)) {
                    if (closed) return;
                    boolean connected = false;
                    try (SSLSocket s = (SSLSocket) factory.createSocket()) {
                        socket = s;
                        Session session = new Session(s, host, token);
                        connected = true;
                        learnLan(session.hello, paired);
                        serve(session, s, factory, token, paired);
                    } catch (Exception ignored) {
                    } finally {
                        outbound = null;
                        socket = null;
                    }
                    // EOF and errors on a live session both invalidate drafts before any new hello.
                    if (connected) break;
                }
                if (!closed) listener.offline("离线 · 重连中");
            } catch (Exception e) {
                if (!closed) listener.offline("请连接 USB 配对");
            }
            try { Thread.sleep(1500); } catch (InterruptedException done) { return; }
        }
    }

    private static final class Session {
        final BufferedReader in;
        final BufferedWriter out;
        final JSONObject hello;
        final String route;

        Session(SSLSocket s, String host, String token) throws Exception {
            s.setTcpNoDelay(true);
            s.connect(new InetSocketAddress(host, 28761), 1500);
            s.setSoTimeout(4000);
            s.startHandshake();
            in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
            out = new BufferedWriter(new OutputStreamWriter(s.getOutputStream(), StandardCharsets.UTF_8));
            write(out, new JSONObject().put("token", token).toString());
            hello = new JSONObject(in.readLine());
            if (!"ready".equals(hello.getString("type"))) throw new IOException();
            route = Routes.kind(host);
            hello.put("link", Routes.label(host, hello.optString("route")));
            s.setSoTimeout(20000);
        }
    }

    private void serve(Session session, SSLSocket s, SSLSocketFactory factory,
                       String token, List<String> paired) throws Exception {
        BlockingQueue<String> q = new ArrayBlockingQueue<>(64);
        outbound = q;
        Thread tx = new Thread(() -> {
            try {
                Heartbeat heartbeat = new Heartbeat(System.nanoTime());
                while (!closed) write(session.out, heartbeat.next(q));
            } catch (Exception stop) {
                try { s.close(); } catch (IOException ignored) {}
            }
        }, "s1-write");
        tx.start();
        try {
            listener.message(session.hello);
            int idle = 0;
            long previous = activity.get();
            String line;
            while (!closed && (line=session.in.readLine()) != null) {
                JSONObject msg = new JSONObject(line);
                if (!"pong".equals(msg.optString("type"))) {
                    if ("approval".equals(msg.optString("type"))) activity.incrementAndGet();
                    listener.message(msg);
                    continue;
                }
                learnLan(msg, paired);
                if ("local".equals(session.route) || paired.isEmpty()) continue;
                if (msg.optBoolean("busy", true)) activity.incrementAndGet();
                long stamp = activity.get();
                if (previous != stamp) idle = 0;
                else if (++idle >= 6) {
                    idle = 0;
                    Set<String> candidates = Routes.lan(learned, paired);
                    if (candidates.isEmpty()) continue;
                    listener.whenIdle(() -> new Thread(() -> {
                        for (String host : candidates) {
                            if (closed || outbound != q || stamp != activity.get()) return;
                            try (SSLSocket probe = (SSLSocket) factory.createSocket()) {
                                new Session(probe, host, token);
                            } catch (Exception unavailable) { continue; }
                            // The UI can start recording or receive an approval during the probe.
                            listener.whenIdle(() -> {
                                if (!closed && outbound == q && stamp == activity.get() && q.isEmpty()) {
                                    outbound = null;
                                    asyncDisconnect(s);
                                }
                            });
                            return;
                        }
                    }, "s1-lan").start());
                }
                previous = stamp;
            }
        } finally { tx.interrupt(); }
    }

    private static void write(BufferedWriter out, String line) throws IOException {
        out.write(line);
        out.newLine();
        out.flush();
    }
    private static void asyncDisconnect(SSLSocket current) {
        if (current != null) new Thread(() -> {
            try { current.close(); } catch (IOException ignored) {}
        }, "s1-close").start();
    }
    void close() {
        closed = true;
        worker.interrupt();
        asyncDisconnect(socket);
    }
}
