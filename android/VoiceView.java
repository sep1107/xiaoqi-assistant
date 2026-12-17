package io.github.sep1107.s1voice;

import android.content.Context;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.text.InputFilter;
import android.text.InputType;
import android.text.TextUtils;
import android.view.*;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;
import java.util.*;
import java.text.SimpleDateFormat;
import org.json.*;

final class VoiceView extends LinearLayout {
    final TextView connection, project, status, progress, keyInfo, mic, cancel;
    final TextView update, chatTab, older, archive, sync, notice, detail;
    final EditText transcript;
    final ListView chat, tasks;
    boolean allowDraftEdit = true;
    private int detailTask;
    private final LinearLayout draft, navigation, actions;
    private final ScrollView noticePane, detailPane;
    private final Wave wave;
    private final MessageList messages = new MessageList();
    private final TaskList jobs = new TaskList();
    private static final int INK=0xff162f36, MUTED=0xff526d71, JADE=0xff006b5d;
    private static final int PAPER=0xfff3f7f6, WHITE=0xffffffff, CORAL=0xffb63637;
    private static final int FOG=0xffe0ece9, MINT=0xffd7f1e7;
    private final SimpleDateFormat clock = new SimpleDateFormat("HH:mm", Locale.CHINA);
    private final SimpleDateFormat date = new SimpleDateFormat("M月d日 HH:mm", Locale.CHINA);
    private boolean center, inDetail;
    private String mode = "IDLE";
    private int selected;
    private final Timeline timeline;
    private final Set<Integer> alerts = new HashSet<>();

    VoiceView(Context ctx, Timeline timeline) {
        super(ctx);
        this.timeline=timeline;
        setOrientation(VERTICAL);
        setBackgroundColor(PAPER);
        setPadding(dp(12), dp(6), dp(12), dp(10));
        LinearLayout header = row(36);
        ImageView logo = new ImageView(ctx);
        logo.setImageResource(ctx.getApplicationInfo().icon);
        header.addView(logo, new LayoutParams(dp(26), dp(26)));
        TextView title = text(header, "小柒助手", 19, INK, 0, -1, 1);
        title.setPadding(dp(8), 0, 0, 0);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        connection = text(header, "", 11, MUTED, -2, dp(24), 0);
        connection.setMaxWidth(dp(133));
        connection.setSingleLine();
        connection.setEllipsize(TextUtils.TruncateAt.END);
        connection.setPadding(dp(9), 0, dp(9), 0);
        connected(false, "离线 · 重连中");
        update=text(header,"更新",12,JADE,dp(46),-1,0);
        update.setGravity(Gravity.CENTER);
        update.setContentDescription("检查小柒助手更新");

        LinearLayout tabs = row(39);
        tabs.setPadding(dp(3), dp(3), dp(3), dp(3));
        tabs.setBackground(round(FOG, 13));
        chatTab = button(tabs, "聊天", 14, 1);
        progress = button(tabs, "任务", 14, 1);
        navigation = row(38);
        project = text(navigation, "小柒助手", 14, INK, 0, -1, 1);
        project.setTypeface(Typeface.DEFAULT_BOLD);
        project.setSingleLine();
        project.setEllipsize(TextUtils.TruncateAt.END);
        project.setPadding(dp(3),0,0,0);
        archive = text(navigation, "", 12, CORAL, -2, -1, 0);
        archive.setGravity(Gravity.CENTER);
        archive.setPadding(dp(8),0,dp(4),0);
        archive.setVisibility(GONE);
        sync = text(navigation, "连接中", 12, JADE, -2, -1, 0);
        sync.setGravity(Gravity.CENTER);
        sync.setPadding(dp(8),0,dp(3),0);

        chat = list();
        chat.setStackFromBottom(true);
        // After delivery, keep the bottom visible on resize only if the reader is still there.
        chat.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob) ->
                chat.setTranscriptMode(AbsListView.TRANSCRIPT_MODE_NORMAL));
        older = label("", 12, JADE);
        older.setGravity(Gravity.CENTER);
        older.setPadding(0,dp(10),0,dp(10));
        chat.addHeaderView(older, null, false);
        chat.setAdapter(messages);
        chat.setOnScrollListener(new AbsListView.OnScrollListener() {
            @Override public void onScrollStateChanged(AbsListView v,int state) {
                if (state!=SCROLL_STATE_IDLE) return;
                if (!bottom() && v.getFirstVisiblePosition()==0 && !timeline.before.isEmpty()) older.performClick();
            }
            @Override public void onScroll(AbsListView v,int f,int c,int t) {}
        });
        tasks = list();
        tasks.setAdapter(jobs);
        detailPane = new ScrollView(ctx);
        addView(detailPane, new LayoutParams(-1,0,1));
        detail = label("",15,INK);
        detail.setPadding(dp(10),dp(10),dp(10),dp(14));
        detail.setBackground(round(WHITE,12));
        detailPane.addView(detail);
        detail.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob) -> detailPane.scrollTo(0,b));
        noticePane = new ScrollView(ctx);
        addView(noticePane,new LayoutParams(-1,dp(66)));
        notice = label("",13,INK);
        notice.setPadding(dp(9),dp(5),dp(9),dp(5));
        notice.setBackground(round(FOG,10));
        noticePane.addView(notice);
        notice.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob) -> noticePane.scrollTo(0,b));
        noticePane.setVisibility(GONE);

        draft = new LinearLayout(ctx);
        draft.setOrientation(VERTICAL);
        draft.setPadding(dp(10),dp(8),dp(10),dp(6));
        addView(draft,new LayoutParams(-1,dp(130)));
        transcript = body(draft,17,"正在听…");
        wave = new Wave(ctx);
        draft.addView(wave,new LayoutParams(-1,dp(24)));
        status = text(this,"",12,JADE,-1,dp(26),0);
        status.setSingleLine();
        status.setEllipsize(TextUtils.TruncateAt.END);
        status.setGravity(Gravity.CENTER);
        actions = row(48);
        mic = button(actions, "按住说话", 16, 2);
        actions.addView(new View(ctx),new LayoutParams(dp(8),1));
        cancel = button(actions, "取消", 15, 1);
        cancel.setBackground(round(FOG,14));
        keyInfo = text(this,"",11,MUTED,-1,dp(23),0);
        keyInfo.setGravity(Gravity.BOTTOM|Gravity.CENTER_HORIZONTAL);
        keyInfo.setSingleLine();
        keyInfo.setEllipsize(TextUtils.TruncateAt.END);
        page(false, false);
        show("IDLE","等待语音输入");
    }

    private ListView list() {
        ListView list = new ListView(getContext());
        list.setSelector(new android.graphics.drawable.ColorDrawable(Color.TRANSPARENT));
        list.setDivider(null);
        list.setVerticalScrollBarEnabled(true);
        list.setOverScrollMode(OVER_SCROLL_IF_CONTENT_SCROLLS);
        list.setFocusable(false);
        addView(list,new LayoutParams(-1,0,1));
        return list;
    }

    private TextView label(String name, int size, int color) {
        TextView t = new TextView(getContext());
        t.setText(name);
        t.setTextSize(size);
        t.setTextColor(color);
        t.setIncludeFontPadding(false);
        t.setLineSpacing(dp(2),1);
        return t;
    }

    private TextView button(LinearLayout row,String name,int size,float weight) {
        TextView t=text(row,name,size,INK,0,-1,weight);
        t.setGravity(Gravity.CENTER);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }

    void page(boolean list, boolean item) {
        center = list;
        inDetail = item;
        if (!item) detailTask = 0;
        navigation.setVisibility(list && !item ? GONE : VISIBLE);
        tasks.setVisibility(list && !item ? VISIBLE : GONE);
        detailPane.setVisibility(item ? VISIBLE : GONE);
        chat.setVisibility(list ? GONE : VISIBLE);
        if (!list) chatTab.setText("聊天");
        chatTab.setBackground(list ? null : round(WHITE,10));
        progress.setBackground(list ? round(WHITE,10) : null);
        progress.setTextColor(list ? JADE : MUTED);
        chatTab.setTextColor(list ? MUTED : JADE);
        actions.setVisibility(list ? GONE : VISIBLE);
        keyInfo.setVisibility(list ? GONE : VISIBLE);
        renderArchiveAction();
        renderNotice();
    }

    void select(int n, String title) {
        selected=n;
        alerts.remove(n);
        project.setText(n==0 ? "置顶  ·  小柒助手" : title);
        sync.setText(n==0 ? "正在同步" : "回总入口");
        older.setText("正在加载对话…");
        notice("");
        renderArchiveAction();
        messages.notifyDataSetChanged();
    }

    void notice(String t) {
        if (t.contentEquals(notice.getText())) return;
        notice.setText(t);
        notice.requestLayout();
        renderNotice();
    }

    private void renderNotice() {
        boolean idle=mode.equals("IDLE");
        noticePane.setVisibility(!center && idle && notice.length()>0 ? VISIBLE : GONE);
    }

    void alert(int number) {
        if(number>0) alerts.add(number);
        jobs.notifyDataSetChanged();
    }

    void showJobs(JSONArray data, int count) {
        jobs.data=data;
        progress.setText(count>0 ? "任务  "+count : "任务" + (alerts.isEmpty() ? "" : "  •"));
        renderArchiveAction();
        jobs.notifyDataSetChanged();
    }

    JSONObject job(int i) { return jobs.getItem(i); }

    JSONObject findJob(int number) {
        for (int i = 0; i < jobs.data.length(); i++) {
            JSONObject t = jobs.data.optJSONObject(i);
            if (t != null && t.optInt("number") == number) return t;
        }
        return null;
    }

    void removeJob(int number) {
        alerts.remove(number);
        JSONArray kept = new JSONArray();
        int active = 0;
        for (int i = 0; i < jobs.data.length(); i++) {
            JSONObject t = jobs.data.optJSONObject(i);
            if (t == null || t.optInt("number") == number) continue;
            if (!t.optBoolean("finished", true)) active++;
            kept.put(t);
        }
        showJobs(kept, active);
    }

    private void renderArchiveAction() {
        int target = center ? (inDetail ? detailTask : 0) : selected;
        JSONObject item = target > 0 ? findJob(target) : null;
        boolean finished = item == null || item.optBoolean("finished", true);
        if (!"IDLE".equals(mode) || target <= 0 || !finished) {
            archive.setVisibility(GONE);
            return;
        }
        boolean hasChat = item != null ? item.optBoolean("chat") : (!center && selected > 0);
        archive.setText(hasChat ? "归档" : "移除");
        archive.setTextColor(hasChat ? MUTED : CORAL);
        archive.setVisibility(VISIBLE);
    }

    void detail(int n,String content) {
        detailTask = n;
        project.setText("任务 "+n+" · 详情");
        sync.setText("返回任务");
        detail.setText(content);
        detail.requestLayout();
        alerts.remove(n);
        renderArchiveAction();
    }

    private boolean bottom() {
        int n=chat.getChildCount();
        return n==0 || (chat.getLastVisiblePosition()>=chat.getCount()-1 &&
            chat.getChildAt(n-1).getBottom()<=chat.getHeight()+dp(12));
    }
    String anchor() {
        int n=chat.getFirstVisiblePosition()-1;
        return n>=0 && n<timeline.rows.size() ? timeline.rows.get(n).id : "";
    }
    int offset() { return chat.getChildCount()>0 ? chat.getChildAt(0).getTop() : 0; }

    void refresh(String anchor, int top, boolean follow, int growth, boolean prepend) {
        older.setText(timeline.before.isEmpty() ?
                (timeline.rows.isEmpty() ? "还没有消息" : "已到最早记录") : "↑  查看更早消息");
        // Let ListView align the bottom edge even when a single reply is taller than the screen.
        boolean latest=follow && !prepend;
        chat.setTranscriptMode(latest ? AbsListView.TRANSCRIPT_MODE_ALWAYS_SCROLL
                                      : AbsListView.TRANSCRIPT_MODE_DISABLED);
        messages.notifyDataSetChanged();
        if (latest) {
            if (center) chatTab.setText("聊天  •");
            return;
        }
        int pos=timeline.index(anchor);
        if (pos>=0) chat.setSelectionFromTop(pos+1,top);
        else if (prepend) chat.setSelectionFromTop(Math.max(0,growth+1),top);
    }

    private final class MessageList extends BaseAdapter {
        public int getCount() {return timeline.rows.size();}
        public Timeline.Item getItem(int i) {return timeline.rows.get(i);}
        public long getItemId(int i) {return i;}
        @Override public boolean isEnabled(int pos) { return false; }
        public View getView(int i, View convert, ViewGroup parent) {
            Timeline.Item m=getItem(i);
            boolean me="user".equals(m.role);
            LinearLayout col=(LinearLayout)convert;
            if(col==null) {
                col=new LinearLayout(getContext());
                col.setOrientation(VERTICAL);
                col.addView(label("",11,MUTED));
                col.addView(label("",15,INK),new LayoutParams(-2,-2));
            }
            col.setGravity(me ? Gravity.END : Gravity.START);
            col.setPadding(me ? dp(28):0,dp(4),me ? 0:dp(24),dp(8));
            TextView time=(TextView)col.getChildAt(0),body=(TextView)col.getChildAt(1);
            Date stamp=new Date(m.at*1000L);
            String at=m.at<=0 ? "" : "   "+(android.text.format.DateUtils.isToday(stamp.getTime()) ? clock : date).format(stamp);
            time.setText((me ? "我" : selected==0 ? "小柒助手" : "助手")+at);
            time.setPadding(dp(3),0,dp(3),dp(4));
            body.setText(m.text);
            body.setPadding(dp(11),dp(8),dp(11),dp(9));
            body.setBackground(round(me ? MINT : WHITE,13));
            return col;
        }
    }

    private final class TaskList extends BaseAdapter {
        JSONArray data = new JSONArray();
        public int getCount() {return data.length();}
        public JSONObject getItem(int i) {return data.optJSONObject(i);}
        public long getItemId(int i) {return getItem(i).optInt("number");}
        @Override public boolean hasStableIds() {return true;}
        public View getView(int i, View convert, ViewGroup parent) {
            JSONObject t=getItem(i);
            int n=t.optInt("number");
            LinearLayout col=new LinearLayout(getContext());
            col.setOrientation(VERTICAL);
            col.setPadding(0,0,0,dp(6));
            boolean end=t.optBoolean("finished");
            if(i==0 || end!=getItem(i-1).optBoolean("finished")) {
                TextView group=label(end ? "最近任务" : "进行中",12,MUTED);
                group.setPadding(dp(4),dp(10),0,dp(6));
                col.addView(group);
            }
            LinearLayout card=new LinearLayout(getContext());
            card.setOrientation(VERTICAL);
            card.setBackground(round(WHITE,13));
            card.setPadding(dp(12),dp(10),dp(10),dp(10));
            col.addView(card,new LayoutParams(-1,-2));
            String title=t.optString("title");
            String project=t.optString("project");
            if(title.equals("项目任务") && !project.isEmpty()) title=project;
            TextView name=label((alerts.contains(n)?"●  ":"")+String.format(Locale.ROOT,"%03d",n)+" · "+title,15,INK);
            name.setSingleLine();
            name.setEllipsize(TextUtils.TruncateAt.END);
            name.setTypeface(Typeface.DEFAULT_BOLD);
            card.addView(name);
            LinearLayout info=new LinearLayout(getContext());
            info.setPadding(0,dp(6),0,0);
            String phase=t.optString("phase");
            int color=phase.contains("授权") ? 0xff965513 : phase.contains("未知") || phase.contains("未完成") || phase.contains("不可用") ? CORAL : JADE;
            String agent="antigravity".equals(t.optString("agent"))?"反重力":"Codex";
            TextView who=text(info,agent+(project.isEmpty()||title.equals(project)?"":" · "+project),12,MUTED,0,-2,1);
            who.setSingleLine();
            who.setEllipsize(TextUtils.TruncateAt.END);
            text(info,phase+(end?"":" "+t.optInt("seconds")+"秒")+"  ›",12,color,-2,-2,0);
            card.addView(info);
            return col;
        }
    }

    void connected(boolean online, String label) {
        connection.setText("●  " + label);
        connection.setTextColor(online ? JADE : MUTED);
        connection.setBackground(round(online ? 0xffd9efe8 : 0xffe4ebeb, 12));
    }

    void show(String state, String statusText) {
        mode = state;
        boolean listening = "RECORDING".equals(state);
        boolean review = "REVIEW".equals(state);
        if (!review) lockDraftEditor();
        int color = listening ? CORAL : review ? 0xff254fa5 : JADE;
        boolean idle="IDLE".equals(state);
        update.setEnabled(idle);
        progress.setEnabled(idle);
        chatTab.setEnabled(idle);
        sync.setEnabled(idle);
        archive.setEnabled(idle);
        renderArchiveAction();
        draft.setVisibility(idle || "SENDING".equals(state) ? GONE : VISIBLE);
        wave.setVisibility(listening ? VISIBLE : GONE);
        renderNotice();
        progress.setAlpha(progress.isEnabled() ? 1f : .45f);
        status.setText(statusText);
        status.setTextColor(color);
        GradientDrawable card = round(WHITE, 18);
        card.setStroke(dp(1), listening || review ? color : 0xffd6e5e1);
        draft.setBackground(card);
        String action;
        switch (state) {
            case "ARMING": action = "继续按住"; break;
            case "RECORDING": action = "松开结束"; break;
            case "FINALIZING": action = "正在识别…"; break;
            case "REVIEW": action = "确认发送"; break;
            case "SENDING": action = "等待回复…"; break;
            default: action = "按住说话";
        }
        mic.setTextColor(WHITE);
        mic.setText(action);
        mic.setBackground(round(color, 15));
        wave.paint.setColor(color);
        if (!listening) level(0);
    }

    void level(float level) {
        wave.value = Math.max(0, Math.min(1, level));
        wave.invalidate();
    }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private GradientDrawable round(int fill, int radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(fill);
        bg.setCornerRadius(dp(radius));
        return bg;
    }

    private LinearLayout row(int h) {
        LinearLayout row = new LinearLayout(getContext());
        row.setGravity(Gravity.CENTER_VERTICAL);
        addView(row, new LayoutParams(-1, dp(h)));
        return row;
    }

    private TextView text(LinearLayout parent, String name, int size, int color, int w, int h, float weight) {
        TextView t = new TextView(getContext());
        t.setText(name);
        t.setTextSize(size);
        t.setTextColor(color);
        t.setGravity(Gravity.CENTER_VERTICAL);
        t.setIncludeFontPadding(false);
        parent.addView(t, new LayoutParams(w, h, weight));
        return t;
    }

    void lockDraftEditor() {
        InputMethodManager imm = getContext().getSystemService(InputMethodManager.class);
        if (imm != null && getWindowToken() != null) imm.hideSoftInputFromWindow(getWindowToken(), 0);
        transcript.clearFocus();
        transcript.setCursorVisible(false);
        transcript.setFocusable(false);
        transcript.setFocusableInTouchMode(false);
        transcript.setLongClickable(false);
    }

    void unlockDraftEditor() {
        if (!"REVIEW".equals(mode)) return;
        if (!allowDraftEdit) {
            status.setText("请先更新 Mac 桥接后再点草稿改字");
            return;
        }
        if (!transcript.isFocusableInTouchMode()) {
            transcript.setFocusable(true);
            transcript.setFocusableInTouchMode(true);
            transcript.setCursorVisible(true);
            transcript.setLongClickable(true);
        }
        transcript.requestFocus();
        if (transcript.getSelectionStart() < 0) transcript.setSelection(transcript.length());
        InputMethodManager imm = getContext().getSystemService(InputMethodManager.class);
        if (imm != null) imm.showSoftInput(transcript, InputMethodManager.SHOW_IMPLICIT);
        status.setText("已可改字 · 改完短按录音键或点确认发送");
    }

    private EditText body(LinearLayout parent, int size, String hint) {
        ScrollView scroll = new ScrollView(getContext());
        parent.addView(scroll, new LayoutParams(-1, 0, 1f));
        EditText t = new EditText(getContext());
        t.setBackground(null);
        t.setTextSize(size);
        t.setTextColor(INK);
        t.setHint(hint);
        t.setHintTextColor(MUTED);
        t.setGravity(Gravity.TOP | Gravity.START);
        t.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        t.setFilters(new InputFilter[]{new InputFilter.LengthFilter(2000)});
        t.setLineSpacing(dp(3), 1f);
        t.setPadding(0, dp(6), 0, dp(4));
        t.setFocusable(false);
        t.setFocusableInTouchMode(false);
        t.setCursorVisible(false);
        t.setLongClickable(false);
        t.setOnClickListener(v -> unlockDraftEditor());
        scroll.setOnClickListener(v -> unlockDraftEditor());
        t.addOnLayoutChangeListener((v, l, top, r, bottom, ol, ot, or, oldBottom) -> {
            if (!t.hasFocus() && bottom > oldBottom && oldBottom <= scroll.getScrollY() + scroll.getHeight() + dp(8))
                scroll.post(() -> scroll.scrollTo(0, Math.max(0, v.getHeight() - scroll.getHeight())));
        });
        scroll.addView(t, new ScrollView.LayoutParams(-1, -2));
        return t;
    }

    private final class Wave extends View {
        final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        float value;
        Wave(Context context) {
            super(context);
            paint.setStrokeWidth(dp(3));
            paint.setStrokeCap(Paint.Cap.ROUND);
        }
        @Override protected void onDraw(Canvas c) {
            float center = getHeight() / 2f;
            int bars = Math.max(1, getWidth() / dp(6));
            paint.setAlpha(value > 0 ? 230 : 85);
            for (int i = 0; i < bars; i++) {
                float x = getWidth() * (i + .5f) / bars;
                float h = value * (center - dp(2)) * (float)(.25 + .75 * Math.abs(Math.sin(i * 1.73 + value * 4)));
                c.drawLine(x, center - h - .1f, x, center + h + .1f, paint);
            }
        }
    }
}
