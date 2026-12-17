package io.github.sep1107.s1voice;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.*;
import android.content.pm.PackageManager;
import android.media.*;
import android.os.*;
import android.util.*;
import android.view.*;
import java.io.File;
import java.util.UUID;
import org.json.JSONObject;

public final class MainActivity extends Activity implements Link.Listener {
    private static final String TAG = "S1Voice";
    private final Handler ui = new Handler(Looper.getMainLooper());
    private VoiceView view;
    private Link link;
    private ApprovalView approvals;
    private AppUpdater updater;
    private AlertDialog archiveDialog;
    private boolean supportsUpdates, supportsArchive, supportsEdit;

    boolean updateAllowed() {
        return canReview() && replyId.isEmpty() && archiveId.isEmpty() && !approvals.pending();
    }
    private boolean online, active, keysReady;
    private ServiceConnection keys;
    private static final String HELPER = "io.github.sep1107.s1keys";
    private final Runnable connectKeys = this::attachKeys;
    private void attachKeys() {
        if (!active || !hasWindowFocus() || keys != null
                || !getSystemService(PowerManager.class).isInteractive()
                || getSystemService(android.app.KeyguardManager.class).isKeyguardLocked()) return;
        view.keyInfo.setText("正在接管侧键…");
        keys = new ServiceConnection() {
            @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                if (keys != this) return;
                Message request = Message.obtain(null, 1);
                request.replyTo = new Messenger(new Handler(getMainLooper(), response -> {
                    if (keys != this) return true;
                    String status = response.getData().getString("status", "FAILED");
                    Log.i(TAG, "keys=" + status);
                    keysReady = "TAKEN".equals(status);
                    if (keysReady) view.keyInfo.setText("侧键已接管　录音键说话 · M 取消");
                    else if ("BUSY".equals(status)) view.keyInfo.setText("录音或服务占用，未接管侧键");
                    else if ("DENIED".equals(status)) view.keyInfo.setText("侧键未授权 · 请用屏幕按钮");
                    else view.keyInfo.setText("侧键未接管 · 请用屏幕按钮");
                    return true;
                }));
                try { new Messenger(binder).send(request); }
                catch (RemoteException e) { onServiceDisconnected(name); }
            }
            @Override public void onServiceDisconnected(ComponentName name) {
                if (keys != this) return;
                keysReady = false;
                view.keyInfo.setText("侧键已断开 · 请用屏幕按钮");
                if ("F1".equals(held)) cancel("侧键已断开");
            }
        };
        Intent service = new Intent().setClassName(HELPER, HELPER + ".SideKeys");
        try { if (bindService(service, keys, BIND_AUTO_CREATE)) return; }
        catch (SecurityException ignored) {}
        keys = null;
        view.keyInfo.setText("未连接侧键组件 · 可用触屏");
    }

    private void detachKeys() {
        ui.removeCallbacks(connectKeys);
        keysReady = false;
        if (keys != null) {
            unbindService(keys);
            keys = null;
        }
    }

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (approvals != null) approvals.refresh();
        if (focused && active) {
            ui.removeCallbacks(connectKeys);
            ui.postDelayed(connectKeys, 100);
        } else {
            if ("F1".equals(held)) cancel("已暂停输入");
            detachKeys();
        }
    }
    private String state = "IDLE", id = "", held = "";
    private final Timeline timeline = new Timeline();
    private int selected, detailNumber, recordingTarget;
    private boolean center, supportsSync, paging;
    private String singleProject="";
    private String selectedName = "小柒助手";
    private String historyId = "", centerId = "", detailId = "", archiveId = "", headTag = "", fetching = "";
    private String replyId = "", sendingId = "", liveQuestion = "", liveAnswer = "";
    private long requestedAt;
    private final Runnable tick = new Runnable() {
        public void run() {
            if (!active || isDestroyed()) return;
            if (online && supportsSync && "IDLE".equals(state) && !approvals.showing()) {
                if (!historyId.isEmpty() && SystemClock.elapsedRealtime()-requestedAt>20000) {
                    historyId="";
                    historyProblem("同步超时，稍后重试");
                }
                loadCenter();
                if (detailNumber>0) loadDetail();
                if (!center && singleProject.isEmpty()) syncHistory();
            }
            ui.postDelayed(this, center ? 4500 : 6500);
        }
    };

    private long downAt;
    private volatile String recording = "";
    private final Runnable arm = () -> startAudio();
    private final Runnable limit = () -> release(false);

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().setStatusBarColor(0xff36545a);

        view = new VoiceView(this,timeline);
        setContentView(view);
        link = new Link(new File(getFilesDir(), "pair.json"), this);
        approvals = new ApprovalView(this, view, link);
        updater = new AppUpdater(this, view.update, link);
        view.update.setOnClickListener(v -> {
            if (updater.busy()) return;
            if (!online) updater.finish("请先连接 Mac");
            else if (!supportsUpdates) updater.finish("请先更新 Mac 桥接");
            else if (!updateAllowed()) updater.finish("请等任务和审批结束再检查");
            else updater.check();
        });
        addContentView(approvals, new ViewGroup.LayoutParams(-1, -1));
        view.mic.setOnTouchListener((v, event) -> {
            switch (event.getActionMasked()) {
                case MotionEvent.ACTION_DOWN: press("触屏"); break;
                case MotionEvent.ACTION_UP:
                    if ("触屏".equals(held)) release(event.getX()<0 || event.getX()>v.getWidth()
                        || event.getY()<0 || event.getY()>v.getHeight());
                    break;
                case MotionEvent.ACTION_CANCEL: if ("触屏".equals(held)) release(true); break;
            }
            return true;
        });
        view.cancel.setOnClickListener(v -> cancel("已取消"));
        view.select(0,"小柒助手");
        view.progress.setOnClickListener(v -> showCenter());
        view.chatTab.setOnClickListener(v -> openChat(selected,selectedName));
        view.sync.setOnClickListener(v -> {
            if (detailNumber>0) showCenter();
            else if (selected>0) openChat(0,"小柒助手");
            else { timeline.tag=""; updateNow(); }
        });
        view.archive.setOnClickListener(v -> {
            int target = center ? detailNumber : selected;
            if (target > 0) confirmArchive(target);
        });
        view.tasks.setOnItemClickListener((parent,row,pos,key) -> openJob(view.job(pos)));
        view.tasks.setOnItemLongClickListener((parent,row,pos,key) -> {
            JSONObject item = view.job(pos);
            if (item != null && item.optInt("number") > 0) confirmArchive(item.optInt("number"));
            return true;
        });
        view.older.setOnClickListener(v -> {
            if (center || !online || !historyId.isEmpty() || !"IDLE".equals(state)) return;
            if (!timeline.before.isEmpty()) history(timeline.before,true);
            else { timeline.tag=""; updateNow(); }
        });
    }

    boolean canReview() {
        return active && online && !isFinishing() && !isDestroyed() && hasWindowFocus()
            && "IDLE".equals(state) && held.isEmpty()
            && getSystemService(PowerManager.class).isInteractive()
            && !getSystemService(android.app.KeyguardManager.class).isKeyguardLocked();
    }

    @Override public void onBackPressed() {
        if (approvals.showing()) approvals.reject();
        else if ("REVIEW".equals(state) && view.transcript.isFocusableInTouchMode()) {
            view.lockDraftEditor();
            view.status.setText("已收起编辑 · 短按发送，M 键取消");
        }
        else if (detailNumber>0) showCenter();
        else if (center) openChat(selected,selectedName);
        else if (selected>0 && "IDLE".equals(state)) openChat(0,"小柒助手");
        else super.onBackPressed();
    }

    private void closeArchiveDialog() {
        if (archiveDialog != null) {
            archiveDialog.dismiss();
            archiveDialog = null;
        }
    }

    private void confirmArchive(int number) {
        if (number <= 0 || approvals.showing() || !"IDLE".equals(state)) return;
        if (!online) { view.status.setText("请先连接 Mac"); return; }
        if (!supportsArchive) { view.status.setText("请先更新 Mac 桥接"); return; }
        if (!archiveId.isEmpty()) { view.status.setText("上一项操作尚未完成，请稍候"); return; }
        JSONObject item = view.findJob(number);
        if (item != null && !item.optBoolean("finished", true)) {
            view.status.setText("任务还在处理中，结束后才能归档");
            return;
        }
        boolean hasChat = item != null ? item.optBoolean("chat") : (!center && selected == number);
        closeArchiveDialog();
        String label = String.format(java.util.Locale.ROOT, "%03d", number);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle((hasChat ? "归档任务 " : "移除任务 ") + label + "？")
                .setMessage(hasChat ? "将归档 Mac 上的原聊天，并从录音笔任务列表收起。"
                        : "这条记录没有可用的原聊天，将从录音笔列表移除。")
                .setPositiveButton(hasChat ? "归档" : "移除", (d, w) -> {
                    if (!online || !supportsArchive || !"IDLE".equals(state) || !archiveId.isEmpty()) return;
                    archiveId = request("archive", number, "", "");
                    if (!archiveId.isEmpty()) {
                        view.status.setText(hasChat ? "正在归档任务…" : "正在移除记录…");
                    }
                })
                .setNegativeButton("取消", null)
                .create();
        if (dialog.getWindow() != null) {
            dialog.getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN);
        }
        archiveDialog = dialog;
        dialog.show();
    }

    private void updateNow() {
        ui.removeCallbacks(tick);
        if (active) ui.post(tick);
    }

    private String request(String type,int number,String before,String known) {
        if (!online || !supportsSync || !active) return "";
        String requestId=UUID.randomUUID().toString();
        return link.send(type,requestId,number,before,known) ? requestId : "";
    }

    private void loadCenter() { centerId=request("center",0,"",""); }
    private void loadDetail() { detailId=request("detail",detailNumber,"",""); }
    private void syncHistory() {
        if (historyId.isEmpty()) history("",false);
    }

    private void history(String cursor,boolean older) {
        paging=older;
        fetching=cursor;
        requestedAt=SystemClock.elapsedRealtime();
        historyId=request("history",selected,cursor,cursor.isEmpty()?timeline.tag:"");
        if (older && !historyId.isEmpty()) view.older.setText("正在加载…");
    }

    private void openChat(int number,String title) {
        if (!"IDLE".equals(state) || approvals.showing()) return;
        boolean change=number!=selected;
        center=false;
        detailNumber=0;
        detailId="";
        if (change) {
            selected=number;
            selectedName=title;
            historyId=replyId=liveAnswer=liveQuestion="";
            timeline.reset();
            view.select(selected,selectedName);
        }
        view.page(false,false);
        chatHeading();
        show("IDLE",online?"按住录音键说话":"连接中，稍后自动补收");
        updateNow();
        Log.i(TAG,"page chat "+selected);
    }

    private void chatHeading() {
        if (selected==0 && !singleProject.isEmpty()) {
            view.project.setText("单目录  ·  "+singleProject);
            view.sync.setText("");
            view.older.setText("单目录模式 · 最近回复见任务详情");
        } else {
            view.project.setText(selected==0?"置顶  ·  小柒助手":selectedName);
            view.sync.setText(selected==0?(online?"同步":"离线"):"回总入口");
        }
    }

    private void showCenter() {
        if (!"IDLE".equals(state) || approvals.showing()) return;
        center=true;
        detailNumber=0;
        detailId="";
        view.page(true,false);
        show("IDLE",online?"点任务查看 · 长按已结束项归档或移除":"离线 · 仅显示上次列表");
        updateNow();
        Log.i(TAG,"page center 0");
    }

    private void openJob(JSONObject t) {
        if(t==null || approvals.showing() || !"IDLE".equals(state) || !center) return;
        int n=t.optInt("number");
        if(n<=0) return;
        if(t.optBoolean("chat")) {
            openChat(n,String.format(java.util.Locale.ROOT,"%03d",n)+" · "+t.optString("project"));
        } else {
            detailNumber=n;
            view.page(true,true);
            view.detail(n,online?"正在读取…":"离线，等候重连");
            show("IDLE","正在更新任务详情…");
            updateNow();
            Log.i(TAG,"page detail "+n);
        }
    }

    private void historyProblem(String reason) {
        timeline.tag="";
        if (selected==0 && !center) view.sync.setText("重试");
        view.older.setText(timeline.before.isEmpty()?"点击重试":"↑  查看更早消息");
        if (!center && "IDLE".equals(state)) show("IDLE",reason);
        if (selected>0 && timeline.rows.isEmpty() && replyId.isEmpty() && liveAnswer.isEmpty() && !center)
            detailId=request("detail",selected,"","");
        Log.i(TAG,"sync error "+selected);
    }

    private void acceptPage(JSONObject msg) {
        historyId="";
        if (msg.optInt("number",-1)!=selected) return;
        String type=msg.optString("type");
        if ("sync_error".equals(type)) {
            if (paging && msg.optBoolean("expired")) {
                timeline.reset();
                view.select(selected,selectedName);
                history("",false);
                return;
            }
            historyProblem(msg.optString("text"));
            return;
        }
        if (selected==0 && !center) view.sync.setText("已同步");
        if ("unchanged".equals(type)) return;
        org.json.JSONArray items=msg.optJSONArray("messages");
        if(items==null) return;
        java.util.ArrayList<Timeline.Item> data=new java.util.ArrayList<>();
        for(int i=0;i<items.length();i++) {
            JSONObject m=items.optJSONObject(i);
            if(m==null || m.optString("id").isEmpty() || m.optString("text").isEmpty()) continue;
            data.add(new Timeline.Item(m.optString("id"),m.optString("role"),m.optString("text"),m.optLong("at")));
        }
        String before=msg.optString("before");
        int oldSize=timeline.rows.size();
        String anchor=view.anchor();
        int offset=view.offset();
        Timeline.Item previous=timeline.last();
        if (paging) {
            timeline.older(data,before);
        } else {
            if(fetching.isEmpty()) headTag=msg.optString("tag");
            String next=timeline.refresh(data,before,fetching.isEmpty());
            if (!next.isEmpty() && !next.equals(fetching)) {
                history(next,false);
                return;
            }
            timeline.tag=headTag;
            if (selected>0 && !msg.optString("title").isEmpty()) {
                selectedName=msg.optString("title");
                if (!center) view.project.setText(selectedName);
            }
            if (!liveAnswer.isEmpty()) clearEcho();
            if (!center && "IDLE".equals(state) && replyId.isEmpty()) {
                view.status.setText("按住录音键说话");
                if (oldSize==0 && liveAnswer.isEmpty() && !detailId.isEmpty()) {
                    detailId="";
                    view.notice("");
                }
            }
        }
        view.refresh(anchor,offset,timeline.tailChanged(previous),timeline.rows.size()-oldSize,paging);
        Log.i(TAG,"sync "+(paging?"older":"chat")+" "+selected+" "+timeline.rows.size());
    }

    private void clearEcho() {
        if (liveAnswer.isEmpty()) return;
        for(int i=timeline.rows.size()-1;i>=Math.max(0,timeline.rows.size()-6);i--) {
            Timeline.Item m=timeline.rows.get(i);
            if ("assistant".equals(m.role) && liveAnswer.endsWith(m.text)) {
                liveAnswer="";
                view.notice("");
                return;
            }
        }
    }

    private void handleReply(String type,String incoming,String text) {
        boolean latest=replyId.equals(incoming);
        boolean terminal="done".equals(type)||"error".equals(type);
        if (terminal) {
            java.util.regex.Matcher m=java.util.regex.Pattern.compile("^任务 (\\d+) · ").matcher(text);
            if(m.find()) {
                int n=Integer.parseInt(m.group(1));
                if (!latest || center || (selected!=n && text.contains("【"))) view.alert(n);
            }
            if(online && active) loadCenter();
        }
        if (!latest) return;
        if (incoming.equals(sendingId)) {
            sendingId="";
            if ("SENDING".equals(state)) show("IDLE","已受理 · 可以继续说话");
        }
        if ("accepted".equals(type)) view.notice("我  ·  "+liveQuestion+"\n"+text);
        if ("delta".equals(type)) view.notice(text);
        if (!terminal) return;
        replyId="";
        liveAnswer="done".equals(type)?text:"";
        view.notice(text);
        clearEcho();
        if (!center && "IDLE".equals(state)) show("IDLE", "done".equals(type)?"已回复 · 按住可继续对话":"本次请求未完成");
        if (!center && active) updateNow();
    }


    private void show(String next, String label) {
        state = next;
        view.show(next, label);
        view.setKeepScreenOn(!"IDLE".equals(next));
        approvals.refresh();
        Log.i(TAG, "state=" + next);
    }

    private static final String SYSTEM_KEY = "com.teemo.broadcast.key";
    private long firstDown;
    private final BroadcastReceiver systemKeys = new BroadcastReceiver() {
        @Override public void onReceive(Context ctx, Intent intent) {
            if (SYSTEM_KEY.equals(intent.getAction()) && intent.hasExtra("down") && hasWindowFocus()) {
                hardware(intent.getIntExtra("key", -1), intent.getBooleanExtra("down", false), false, "S1");
            }
        }
    };

    @Override public boolean dispatchKeyEvent(KeyEvent e) {
        int code = e.getKeyCode();
        if (code != KeyEvent.KEYCODE_F1 && code != KeyEvent.KEYCODE_F2) return super.dispatchKeyEvent(e);
        if (e.getRepeatCount() == 0) hardware(code, e.getAction() == KeyEvent.ACTION_DOWN, e.isCanceled(), "Android");
        return true;
    }

    private void hardware(int code, boolean down, boolean canceled, String source) {
        if (!active || !keysReady || !hasWindowFocus() || (code != KeyEvent.KEYCODE_F1 && code != KeyEvent.KEYCODE_F2)) return;
        if (approvals.showing()) {
            if (code == KeyEvent.KEYCODE_F2 && down) approvals.reject();
            return;
        }
        String key = code == KeyEvent.KEYCODE_F1 ? "F1" : "F2";
        if (down && !key.equals(held)) firstDown = SystemClock.uptimeMillis();
        String desc = key + (down ? " 按下" : " 松开 · " + (SystemClock.uptimeMillis()-firstDown) + " ms");
        Log.i(TAG, source + " " + desc);
        view.keyInfo.setText(desc);
        if (code == KeyEvent.KEYCODE_F2) {
            if (down) cancel("已取消");
        } else if (down) press(key);
        else if ("F1".equals(held)) release(canceled);
    }

    private void press(String source) {
        if (approvals.showing() || !active || !held.isEmpty() || !("IDLE".equals(state) || "REVIEW".equals(state))) return;
        if (center) { view.status.setText("请先回到聊天页，再按住说话"); return; }
        if (!online) { show("IDLE", "请先连接 Mac"); return; }
        if (selected>0 && !supportsSync) { show("IDLE","请先更新 Mac 桥接"); return; }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
            return;
        }
        updater.cancel();
        held = source;
        downAt = SystemClock.uptimeMillis();
        if ("REVIEW".equals(state)) return;
        show("ARMING", "继续按住，亮红后说话");
        ui.postDelayed(arm, 280);
    }

    private void release(boolean canceled) {
        if (held.isEmpty()) return;
        held = "";
        ui.removeCallbacks(arm);
        ui.removeCallbacks(limit);
        if (canceled) { cancel("已取消"); return; }
        switch (state) {
            case "ARMING": show("IDLE", "按住录音键说话"); break;
            case "RECORDING":
                recording = "";
                show("FINALIZING", "正在整理文字…");
                if (!link.send("end", id)) cancel("连接已断开");
                break;
            case "REVIEW":
                if (SystemClock.uptimeMillis()-downAt >= 600) {
                    show("REVIEW", "短按发送，点文字可改字，M 键取消");
                } else {
                    String edited = view.transcript.getText().toString().trim();
                    if (edited.isEmpty()) {
                        show("REVIEW", "文字不能为空 · 点击补充或按 M 取消");
                    } else if ((recordingTarget==0 || supportsSync)
                            && (supportsEdit ? link.sendDraft(id, recordingTarget, edited)
                                             : link.send("send", id, recordingTarget, "", ""))) {
                        view.lockDraftEditor();
                        replyId = sendingId = id;
                        liveQuestion = edited;
                        liveAnswer = id = "";
                        view.notice("");
                        show("SENDING", "已确认，正在等待回复");
                    } else cancel("未发送，连接已断开");
                }
                break;
        }
    }

    private void startAudio() {
        if (!"ARMING".equals(state) || !active) return;
        recordingTarget=selected;
        id = UUID.randomUUID().toString();
        if (!link.send("begin", id)) { cancel("连接已断开"); return; }
        view.transcript.setText("");
        view.transcript.setHint("正在听…");
        show("RECORDING", "正在录音 · 松开后核对");
        recording = id;
        String current = id;
        new Thread(() -> capture(current), "s1-audio").start();
        ui.postDelayed(limit, 60000);
    }

    private void capture(String current) {
        AudioRecord mic = null;
        try {
            int min = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            mic = new AudioRecord(MediaRecorder.AudioSource.MIC, 16000, AudioFormat.CHANNEL_IN_MONO,
                                  AudioFormat.ENCODING_PCM_16BIT, Math.max(min*2, 8192));
            if (!current.equals(recording)) return;
            mic.startRecording();
            if (mic.getRecordingState()!=AudioRecord.RECORDSTATE_RECORDING) throw new IllegalStateException();
            byte[] buf = new byte[2560];
            while (current.equals(recording)) {
                int len = mic.read(buf, 0, buf.length);
                if (len <= 0) throw new IllegalStateException();
                int peak = 0;
                for (int i=1; i<len; i+=2) peak = Math.max(peak, Math.abs((buf[i]<<8)|(buf[i-1]&255)));
                final float level = peak / 6000f;
                final String pcm = Base64.encodeToString(buf, 0, len, Base64.NO_WRAP);
                ui.post(() -> {
                    if (current.equals(recording)) {
                        view.level(level);
                        if (!link.send("pcm", pcm)) cancel("音频连接中断，请重试");
                    }
                });
            }
        } catch (RuntimeException error) {
            ui.post(() -> { if (current.equals(recording)) cancel("无法录音，请检查麦克风占用"); });
        } finally {
            if (mic != null) mic.release();
        }
    }

    private void cancel(String reason) {
        if ("SENDING".equals(state)) return;
        ui.removeCallbacks(arm);
        ui.removeCallbacks(limit);
        held = recording = "";
        if (!id.isEmpty()) link.send("cancel", id);
        id = "";
        view.transcript.setText("");
        view.transcript.setHint("按住录音键，松开后核对文字。");
        show("IDLE", reason);
    }

    @Override public void message(JSONObject msg) {
        ui.post(() -> {
            if (isDestroyed()) return;
            String type = msg.optString("type"), text = msg.optString("text");
            if ("ready".equals(type)) {
                online = true;
                view.connected(true, msg.optString("link")+" 已连接");
                supportsSync=msg.optInt("sync")==1;
                supportsUpdates=msg.optInt("updates")==1;
                supportsArchive=msg.optInt("archive")==1;
                supportsEdit=msg.optInt("edit")==1;
                view.allowDraftEdit=supportsEdit;
                String project=msg.optBoolean("inbox",true) ? "" : text;
                if (!project.equals(singleProject)) {
                    singleProject=project;
                    selected=detailNumber=0;
                    selectedName="小柒助手";
                    center=false;
                    timeline.reset();
                    view.select(0,selectedName);
                    view.showJobs(new org.json.JSONArray(),0);
                    view.page(false,false);
                }
                if (!center) chatHeading();
                historyId=timeline.tag="";
                if ("IDLE".equals(state)) show("IDLE",supportsSync ?
                        (center?"正在更新任务…":singleProject.isEmpty()?"正在同步对话…":"按住录音键说话") : "请先更新 Mac 桥接");
                updateNow();
                Log.i(TAG, "ready " + msg.optString("link"));
                return;
            }
            String incoming = msg.optString("id");
            if (type.startsWith("update_")) { updater.receive(msg); return; }
            if ("approval".equals(type)) { updater.cancel(); approvals.receive(msg); return; }
            if ("approval_end".equals(type)) { approvals.end(incoming, text); return; }
            if (incoming.isEmpty()) return;
            if ("center".equals(type)) {
                if (!incoming.equals(centerId) || msg.optJSONArray("tasks")==null) return;
                int count=msg.optInt("active");
                org.json.JSONArray list=msg.optJSONArray("tasks");
                view.showJobs(list,count);
                if (center && detailNumber==0) {
                    view.status.setText(list.length()==0 ? "暂无任务" :
                            (count>0 ? count+" 项进行中 · 点击查看" : "点任务查看 · 长按已结束项归档或移除"));
                    Log.i(TAG,"page tasks "+list.length());
                }
                return;
            }
            if ("archived".equals(type) || "archive_error".equals(type)) {
                if (!incoming.equals(archiveId)) return;
                archiveId="";
                int n=msg.optInt("number",-1);
                if ("archived".equals(type)) {
                    view.removeJob(n);
                    if (selected==n) {
                        selected=0;
                        selectedName="小柒助手";
                        historyId=replyId=liveAnswer=liveQuestion="";
                        timeline.reset();
                        view.select(0,selectedName);
                        if (!center) chatHeading();
                    }
                    if (detailNumber==n) showCenter();
                    loadCenter();
                }
                view.status.setText(text);
                return;
            }
            if ("detail".equals(type)) {
                if (!incoming.equals(detailId)) return;
                int n=msg.optInt("number",-1);
                if (center && n==detailNumber && !text.contentEquals(view.detail.getText())) {
                    view.detail(n,text);
                    view.status.setText("返回任务列表或切换聊天");
                } else if (!center && n==selected && timeline.rows.isEmpty() && replyId.isEmpty()) {
                    view.notice(text);
                }
                return;
            }
            if ("history".equals(type) || "unchanged".equals(type) || "sync_error".equals(type)) {
                if (incoming.equals(historyId)) acceptPage(msg);
                return;
            }
            if ("accepted".equals(type) || "delta".equals(type) || "done".equals(type)
                    || ("error".equals(type) && !id.equals(incoming))) {
                handleReply(type,incoming,text);
                return;
            }
            if (id.isEmpty() || !id.equals(incoming)) return;
            switch (type) {
                case "partial":
                    if ("RECORDING".equals(state)) view.transcript.setText(text);
                    break;
                case "final":
                    if (!"FINALIZING".equals(state)) break;
                    if (text.trim().isEmpty()) { cancel("没听清，请重新按住说话"); break; }
                    view.transcript.setText(text);
                    show("REVIEW", supportsEdit ? "请核对 · 短按发送，点文字可改字" : "请核对 · 短按发送，M 键取消");
                    break;
                case "error": cancel(text); break;
            }
        });
    }

    @Override public void whenIdle(Runnable switchLink) {
        ui.post(() -> {
            if (!isDestroyed() && online && "IDLE".equals(state) && held.isEmpty()
                    && replyId.isEmpty() && archiveId.isEmpty()
                    && (archiveDialog == null || !archiveDialog.isShowing())
                    && !updater.busy() && !approvals.pending()) switchLink.run();
        });
    }

    @Override public void offline(String reason) {
        ui.post(() -> {
            if (isDestroyed()) return;
            view.connected(false, reason);
            if (!online) return;
            closeArchiveDialog();
            updater.cancel();
            online = supportsSync = supportsArchive = supportsEdit = false;
            historyId=centerId=detailId=archiveId=sendingId="";
            if (!center && selected==0) view.sync.setText("离线");
            approvals.clear();
            if (!replyId.isEmpty()) {
                replyId = "";
                view.notice("连接中断，未自动重发。请重连后核对聊天和任务。");
            }
            if ("SENDING".equals(state) || "IDLE".equals(state)) show("IDLE", "连接中断");
            else cancel("已断开，草稿已取消");
        });
    }
    @Override protected void onResume() {
        super.onResume();
        active = true;
        updateNow();
        approvals.refresh();
        if (hasWindowFocus()) ui.postDelayed(connectKeys, 100);
        registerReceiver(systemKeys, new IntentFilter(SYSTEM_KEY), "android.permission.DUMP", ui);
    }
    @Override protected void onPause() {
        active = false;
        closeArchiveDialog();
        updater.cancel();
        ui.removeCallbacks(tick);
        approvals.refresh();
        detachKeys();
        unregisterReceiver(systemKeys);
        if (!"IDLE".equals(state)) cancel("已暂停输入");
        super.onPause();
    }
    @Override protected void onDestroy() { closeArchiveDialog(); ui.removeCallbacks(tick); approvals.clear(); link.close(); super.onDestroy(); }
}
