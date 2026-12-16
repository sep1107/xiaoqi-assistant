package io.github.sep1107.s1voice;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.util.Base64;
import android.util.Log;
import android.widget.*;
import java.io.*;
import java.util.UUID;
import org.json.JSONObject;

/** Updates travel over the already paired channel. Only Android can approve installation. */
final class AppUpdater {
    private final MainActivity owner;
    private final TextView button;
    private final Link link;
    private final Handler ui=new Handler(Looper.getMainLooper());
    private String id="";
    private UpdatePackage download;
    private AlertDialog dialog;
    private final Runnable timeout=() -> finish("更新超时，请重试");

    AppUpdater(MainActivity owner, TextView button, Link link) {
        this.owner=owner;
        this.button=button;
        this.link=link;
    }

    boolean busy() { return !id.isEmpty(); }

    void cancel() {
        ui.removeCallbacks(timeout);
        id="";
        download=null;
        if (dialog!=null) dialog.dismiss();
        dialog=null;
        button.setText("更新");
    }

    void finish(String message) {
        cancel();
        Toast.makeText(owner,message,Toast.LENGTH_LONG).show();
    }

    void check() {
        if (!owner.updateAllowed() || busy()) return;
        id=UUID.randomUUID().toString();
        button.setText("检查中");
        ui.postDelayed(timeout,35000);
        if (!link.send("update_check",id)) finish("请先连接 Mac");
    }

    private void offer(JSONObject msg) throws Exception {
        if (download!=null || !owner.updateAllowed()) { cancel(); return; }
        PackageManager pm=owner.getPackageManager();
        PackageInfo local=pm.getPackageInfo(owner.getPackageName(),0);
        download=new UpdatePackage(msg.getString("version"),msg.getInt("size"),msg.getString("sha256"));
        if (!download.newer(local.versionName)) {
            Log.i("S1Voice","update current "+local.versionName);
            finish("已是最新版本 "+local.versionName);
            return;
        }
        ui.removeCallbacks(timeout);
        boolean allowed=pm.canRequestPackageInstalls();
        button.setText("新版");
        dialog=new AlertDialog.Builder(owner)
            .setTitle("更新小柒助手")
            .setMessage(local.versionName+" → "+download.version+"  ·  "+((download.bytes.length+1023)/1024)+" KB\n\n"+
                (allowed ? "从 GitHub 下载主程序，校验签名后由系统确认安装。"
                         : "请允许小柒助手安装应用，再返回点「更新」。也可以用 USB 安装。"))
            .setNegativeButton("取消",(d,w) -> cancel())
            .setOnCancelListener(d -> cancel())
            .setPositiveButton(allowed?"下载":"去设置",(d,w) -> {
                dialog=null;
                if (!busy()) return;
                if (!allowed) {
                    cancel();
                    try {
                        owner.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:"+owner.getPackageName())));
                    } catch (RuntimeException e) { finish("设备不支持授权，请用 USB 更新"); }
                    return;
                }
                id=UUID.randomUUID().toString();
                button.setText("下载中");
                ui.postDelayed(timeout,90000);
                if (!link.send("update_download",id)) finish("连接中断，请重试");
            }).show();
    }

    void receive(JSONObject msg) {
        if (!busy() || !id.equals(msg.optString("id"))) return;
        try {
            switch(msg.getString("type")) {
                case "update_error": finish(msg.optString("text","检查更新失败")); break;
                case "update_info": offer(msg); break;
                case "update_chunk": download.append(Base64.decode(msg.getString("text"),Base64.DEFAULT)); break;
                case "update_done":
                    String ticket=id;
                    UpdatePackage apk=download;
                    download=null;
                    button.setText("校验中");
                    new Thread(() -> verify(ticket,apk),"s1-update").start();
                    break;
            }
        } catch (Exception e) { finish("更新数据无效，未安装"); }
    }

    private void verify(String ticket, UpdatePackage apk) {
        File file=new File(owner.getCacheDir(),"S1Voice.apk");
        try {
            if (!apk.intact()) throw new IOException();
            try (FileOutputStream stream=new FileOutputStream(file)) { stream.write(apk.bytes); }
            PackageManager pm=owner.getPackageManager();
            PackageInfo old=pm.getPackageInfo(owner.getPackageName(),PackageManager.GET_SIGNATURES);
            PackageInfo next=pm.getPackageArchiveInfo(file.getPath(),PackageManager.GET_SIGNATURES);
            if (next==null || !apk.newer(old.versionName) ||
                    !apk.matches(old.packageName,next.packageName,next.versionName,old.versionCode,next.versionCode,
                                 old.signatures,next.signatures)) throw new IOException();
            ui.post(() -> {
                if (!ticket.equals(id)) return;
                if (!owner.updateAllowed()) { cancel(); return; }
                install(apk);
            });
        } catch (Exception e) {
            ui.post(() -> { if(ticket.equals(id)) finish("安装包或签名校验失败，未安装"); });
        }
    }

    private void install(UpdatePackage apk) {
        PackageInstaller installer=owner.getPackageManager().getPackageInstaller();
        int session=-1;
        try {
            PackageInstaller.SessionParams params=new PackageInstaller.SessionParams(
                    PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName(owner.getPackageName());
            params.setSize(apk.bytes.length);
            session=installer.createSession(params);
            try (PackageInstaller.Session writer=installer.openSession(session)) {
                try (OutputStream out=writer.openWrite("base.apk",0,apk.bytes.length)) {
                    out.write(apk.bytes);
                    writer.fsync(out);
                }
                Intent result=new Intent(owner,InstallResult.class);
                int flags=Build.VERSION.SDK_INT>=31 ? PendingIntent.FLAG_MUTABLE : 0;
                writer.commit(PendingIntent.getBroadcast(owner,session,result,flags).getIntentSender());
            }
            cancel();
        } catch (Exception e) {
            if (session!=-1) try { installer.abandonSession(session); } catch (RuntimeException ignored) {}
            finish("无法打开安装程序，请用 USB 更新");
        }
    }
}
