package io.github.sep1107.s1voice;

import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.SystemClock;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.util.ArrayDeque;
import java.util.Iterator;
import java.util.UUID;
import org.json.JSONObject;

/** Main-thread approval queue. No connection to the voice draft or reply ID. */
final class ApprovalView extends LinearLayout {
    private static final int INK = 0xff172d33, TEAL = 0xff006d60, RED = 0xffaf3434;
    private static final long HOLD_MS = 1000;

    private static final class Request {
        final String id, text, scope;
        final int number;
        final long expires;
        Request(JSONObject msg) {
            id = msg.optString("id");
            text = msg.optString("text");
            scope = msg.optString("scope");
            number = msg.optInt("number");
            expires = SystemClock.elapsedRealtime() + Math.min(90, msg.optInt("seconds")) * 1000L;
        }
    }

    private final MainActivity owner;
    private final VoiceView voice;
    private final Link link;
    private final ArrayDeque<Request> queue = new ArrayDeque<>();
    private final TextView task, clock, scope, detail, note, allow;
    private final ScrollView scroll;
    private final Runnable tick = this::refresh;
    private Request current, pressing;
    private long pressedAt, lastReject;
    private boolean reviewed;
    private final Runnable holdHint = () -> markHeld();

    ApprovalView(MainActivity owner, VoiceView voice, Link link) {
        super(owner);
        this.owner = owner;
        this.voice = voice;
        this.link = link;
        setOrientation(VERTICAL);
        setPadding(dp(13), dp(10), dp(13), dp(12));
        setBackgroundColor(0xfff5f8f7);
        setVisibility(GONE);
        setClickable(true);
        setKeepScreenOn(true);

        LinearLayout header = row(32);
        task = label(header, 17, INK, 0, -1, 1);
        clock = label(header, 13, TEAL, dp(61), dp(25), 0);
        clock.setBackground(round(0xffd9efe8, 12));
        clock.setGravity(Gravity.CENTER);
        scope = label(this, 13, TEAL, -1, dp(31), 0);

        scroll = new ScrollView(owner);
        scroll.setBackground(round(0xffffffff, 14));
        scroll.setScrollbarFadingEnabled(false);
        addView(scroll, new LayoutParams(-1, 0, 1));
        detail = new TextView(owner);
        detail.setTextColor(INK);
        detail.setTextSize(15);
        detail.setTextDirection(TEXT_DIRECTION_LTR);
        detail.setPadding(dp(11), dp(10), dp(12), dp(10));
        detail.setLineSpacing(dp(3), 1f);
        scroll.addView(detail, new ScrollView.LayoutParams(-1, -2));
        scroll.setOnScrollChangeListener((v, x, y, oldX, oldY) -> checkRead());
        detail.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob) -> post(this::checkRead));

        note = label(this, 12, 0xff587075, -1, dp(32), 0);
        LinearLayout actions = row(48);
        TextView deny = label(actions, 16, RED, 0, -1, 1);
        deny.setGravity(Gravity.CENTER);
        deny.setBackground(round(0xffffe6e2, 14));
        deny.setText("拒绝");
        deny.setOnClickListener(v -> reject());
        actions.addView(new View(owner), new LayoutParams(dp(8), 1));
        allow = label(actions, 16, 0xffffffff, 0, -1, 1.65f);
        allow.setGravity(Gravity.CENTER);
        allow.setBackground(round(TEAL, 14));
        allow.setOnTouchListener(this::touch);
    }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }
    private GradientDrawable round(int fill, int radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(fill);
        bg.setCornerRadius(dp(radius));
        return bg;
    }
    private LinearLayout row(int h) {
        LinearLayout row = new LinearLayout(owner);
        row.setGravity(Gravity.CENTER_VERTICAL);
        addView(row, new LayoutParams(-1, dp(h)));
        return row;
    }
    private TextView label(LinearLayout parent, int size, int color, int w, int h, float weight) {
        TextView t = new TextView(owner);
        t.setGravity(Gravity.CENTER_VERTICAL);
        t.setTextSize(size);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setTextColor(color);
        parent.addView(t, new LayoutParams(w, h, weight));
        return t;
    }

    void receive(JSONObject msg) {
        Request req = new Request(msg);
        for (Request pending : queue) if (pending.id.equals(req.id)) return;
        try {
            if (!UUID.fromString(req.id).toString().equals(req.id)) return;
        } catch (IllegalArgumentException invalid) { return; }
        if (req.number < 1 || req.text.trim().isEmpty()
                || !("仅本次操作".equals(req.scope) || "本轮任务".equals(req.scope))) {
            link.send("deny", req.id);
            return;
        }
        queue.add(req);
        refresh();
    }

    void end(String id, String text) {
        queue.removeIf(r -> r.id.equals(id));
        if (owner.canReview() && !text.isEmpty()) Toast.makeText(owner, text, Toast.LENGTH_SHORT).show();
        refresh();
    }

    void clear() {
        queue.clear();
        refresh();
    }

    boolean showing() { return current != null; }
    boolean pending() { return !queue.isEmpty(); }

    void refresh() {
        removeCallbacks(tick);
        long now = SystemClock.elapsedRealtime();
        for (Iterator<Request> it = queue.iterator(); it.hasNext();) {
            Request req = it.next();
            if (req.expires <= now) {
                it.remove();
                link.send("deny", req.id);
            }
        }
        if (!queue.isEmpty()) postDelayed(tick, 500);
        Request next = !queue.isEmpty() && owner.canReview() ? queue.peek() : null;
        if (next != current) {
            cancelPress();
            current = next;
            reviewed = false;
            if (next == null) {
                detail.setText("");
                setVisibility(GONE);
                voice.setVisibility(VISIBLE);
                return;
            }
            voice.setVisibility(INVISIBLE);
            setVisibility(VISIBLE);
            task.setText("任务 " + next.number + " · 授权确认");
            detail.setText(next.text);
            scroll.scrollTo(0, 0);
            showHint();
            post(this::checkRead);
        }
        if (current == null) return;
        checkRead();
        scope.setText("授权范围  " + current.scope + (queue.size() > 1 ? "  ·  另有 " + (queue.size()-1) + " 项" : ""));
        long seconds = (current.expires - now + 999) / 1000;
        clock.setText(seconds + " 秒");
        clock.setTextColor(seconds <= 15 ? RED : TEAL);
    }

    private void checkRead() {
        if (current == null || reviewed || scroll.getHeight() == 0 || detail.isLayoutRequested()) return;
        if (!scroll.canScrollVertically(1)) {
            reviewed = true;
            showHint();
        }
    }

    private void showHint() {
        allow.setText(reviewed ? "长按允许" : "请先上滑");
        allow.setAlpha(reviewed ? 1f : .52f);
        note.setText(reviewed ? "长按 1 秒松开确认 · M 键拒绝" : "上滑核对完整内容 · M 键拒绝");
    }

    private void markHeld() {
        if (pressing == current && current != null) allow.setText("松开允许");
    }

    private void cancelPress() {
        removeCallbacks(holdHint);
        pressing = null;
        allow.setPressed(false);
        showHint();
    }

    private boolean touch(View button, MotionEvent e) {
        if (current == null || !reviewed || !owner.canReview() || e.getPointerCount() != 1
                || !e.isFromSource(android.view.InputDevice.SOURCE_TOUCHSCREEN)
                || (e.getFlags() & (MotionEvent.FLAG_WINDOW_IS_OBSCURED
                    | MotionEvent.FLAG_WINDOW_IS_PARTIALLY_OBSCURED)) != 0
                || e.getX() < 0 || e.getY() < 0 || e.getX() >= button.getWidth()
                || e.getY() >= button.getHeight()) {
            cancelPress();
            return true;
        }
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                pressing = current;
                pressedAt = e.getEventTime();
                allow.setPressed(true);
                allow.setText("继续按住…");
                postDelayed(holdHint, HOLD_MS);
                break;
            case MotionEvent.ACTION_UP:
                if (pressing == current && e.getEventTime() - pressedAt >= HOLD_MS) answer(true);
                else cancelPress();
                break;
            case MotionEvent.ACTION_CANCEL: cancelPress(); break;
        }
        return true;
    }

    void reject() {
        long now = SystemClock.elapsedRealtime();
        // Android and the S1 broadcast can report one physical key twice.
        if (current == null || now - lastReject < 350) return;
        lastReject = now;
        answer(false);
    }

    private void answer(boolean allowOnce) {
        if (current == null || !owner.canReview()) return;
        boolean valid = current.expires > SystemClock.elapsedRealtime();
        boolean sent = link.send(allowOnce && valid ? "approve_once" : "deny", current.id);
        queue.remove(current);
        refresh();
        if (!sent) Toast.makeText(owner, "未送达，未自动授权", Toast.LENGTH_SHORT).show();
    }
}
