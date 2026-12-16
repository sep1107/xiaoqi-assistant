"""只写入当前用户的 LaunchAgent 配置，不切换运行中的桥接。"""
import os
from pathlib import Path
import plistlib
import stat
from tempfile import NamedTemporaryFile


LABEL = "io.github.sep1107.s1voice.bridge"


def check_path(path, *, directory=False):
    info = path.lstat()
    matches = stat.S_ISDIR if directory else stat.S_ISREG
    if not matches(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise PermissionError(f"请检查文件类型、归属和写入权限：{path}")


def install(root, home):
    root = root.resolve()
    launcher = root / "启动小柒助手.command"
    build = root / "build"
    out, err = build / "bridge.log", build / "bridge-errors.log"
    check_path(root, directory=True)
    check_path(launcher)
    build.mkdir(mode=0o700, exist_ok=True)
    check_path(build, directory=True)
    for log in (out, err):
        if log.exists() or log.is_symlink():
            check_path(log)

    config = plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": ["/bin/bash", str(launcher)],
        "WorkingDirectory": str(root),
        "StandardOutPath": str(out),
        "StandardErrorPath": str(err),
        "LimitLoadToSessionType": "Aqua",
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 15,
        "Umask": 0o077,
    })
    agents = home / "Library" / "LaunchAgents"
    agents.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_path(agents, directory=True)
    target = agents / f"{LABEL}.plist"
    # 原子发布完整配置。若同名文件已经存在，只接受完全相同的配置。
    with NamedTemporaryFile(dir=agents) as pending:
        pending.write(config)
        pending.flush()
        try:
            os.link(pending.name, target)
        except FileExistsError:
            check_path(target)
            if target.read_bytes() != config:
                raise FileExistsError(f"同名配置已存在，未覆盖：{target}") from None
    return target


if __name__ == "__main__":
    try:
        print(install(Path(__file__).resolve().parents[1], Path.home()))
    except OSError as error:
        raise SystemExit(str(error))
