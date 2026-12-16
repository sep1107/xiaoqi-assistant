# Fixed commands only. stdin is a lifetime signal from the bound service.
export PATH=/system/bin:/system/xbin
stock=com.sogou.iot.b1pro.launcher
stop_with() { echo "$1"; exit 1; }
[ "$(id -u)" = 0 ] || stop_with DENIED
[ "$(getprop ro.product.model)" = "S1 AI Recorder" ] || stop_with UNSUPPORTED
cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME |
    grep -q '^com.ioslauncher.pro/' || stop_with HOME
state=$(dumpsys package "$stock" | grep 'User 0:' | head -1)
echo "$state" | grep -q 'installed=true.*enabled=0' || stop_with UNSUPPORTED
if ! echo "$state" | grep -q 'stopped=true'; then
    services=$(dumpsys activity services "$stock") || stop_with BUSY
    echo "$services" | grep -q 'ACTIVITY MANAGER SERVICES' || stop_with BUSY
    echo "$services" | grep -qE 'isForeground=true|DownloadService|RecordingService' && stop_with BUSY
    recordings=$(dumpsys audio | sed -n '/RecordActivityMonitor dump time:/,/^Event logs:/p')
    echo "$recordings" | grep -q '^Event logs:' || stop_with BUSY
    echo "$recordings" | sed '1d;$d' | grep -q '[^[:space:]]' && stop_with BUSY
fi
echo CHECKED
read -r ready || exit 0
[ "$ready" = "take" ] || exit 0
dumpsys window windows | grep -Eq 'mCurrentFocus=.* io\.github\.sep1107\.s1voice/(io\.github\.sep1107\.s1voice)?\.MainActivity[} ]' || stop_with BACKGROUND
restore() {
    am broadcast --user 0 --include-stopped-packages -a io.github.sep1107.s1voice.RELEASE_KEYS \
        -n com.sogou.iot.b1pro.launcher/com.sogou.tm.commonlib.log.receiver.DateTimeReceiver >/dev/null
}
trap restore EXIT
trap 'exit 0' HUP TERM
if ! echo "$state" | grep -q 'stopped=true'; then
    am force-stop --user 0 "$stock" || stop_with FAILED
fi
dumpsys package "$stock" | grep -q 'User 0:.*stopped=true' || stop_with FAILED
echo TAKEN
# Closing the pipe on pause, unbind or client death releases the original app.
read -r finished
exit 0
