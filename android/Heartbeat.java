package io.github.sep1107.s1voice;

import java.util.concurrent.BlockingQueue;
import java.util.concurrent.TimeUnit;

/** Send a ping every five seconds even during continuous silent PCM. */
final class Heartbeat {
    private static final long INTERVAL = TimeUnit.SECONDS.toNanos(5);
    private long last;

    Heartbeat(long start) { last = start; }

    String next(BlockingQueue<String> queue) throws InterruptedException {
        long left = INTERVAL - (System.nanoTime() - last);
        if (left > 0) {
            String line = queue.poll(left, TimeUnit.NANOSECONDS);
            if (line != null) return line;
        }
        last = System.nanoTime();
        return "{\"type\":\"ping\"}";
    }
}
