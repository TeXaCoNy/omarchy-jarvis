"""Transactional user install. Run through bin/setup, including --rollback."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
SHARE = Path(os.getenv("XDG_DATA_HOME") or HOME / ".local/share")
DATA = SHARE / "jarvis"
STATE = DATA / ".install-history"
VOICES = DATA / "voices"
BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODELS = {
    "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check(path):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Invalid install path: {path}")
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError(f"Refusing symbolic link: {part}")


def identity(path):
    if path.is_dir():
        return ["directory", path.stat().st_ino]
    if path.is_file():
        return [digest(path), stat.S_IMODE(path.stat().st_mode)]
    if path.exists():
        raise ValueError(f"Unexpected file type: {path}")
    return None


def publish(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp) / "new"
        shutil.copy2(source, staged)
        os.replace(staged, dest)


def record(folder, rows):
    temp = folder / "pending"
    temp.write_text(json.dumps(rows))
    os.replace(temp, folder / "manifest")


def restore(folder):
    rows = json.loads((folder / "manifest").read_text())
    for row in rows:
        path = Path(row["path"])
        check(path)
        current = identity(path)
        if current not in (row["before"], row["after"]):
            if not (row["venv"] and current is None and (folder / row["key"]).exists()):
                raise ValueError(f"Changed since setup, refusing overwrite: {path}")
    while rows:
        row = rows[-1]
        path = Path(row["path"])
        saved = folder / row["key"]
        if identity(path) != row["before"]:
            if row["venv"]:
                if path.exists():
                    path.rename(folder / "retired-venv")
                if saved.exists():
                    saved.rename(path)
            elif row["before"] is None:
                path.unlink(missing_ok=True)
            else:
                if identity(saved) != row["before"]:
                    raise ValueError(f"Backup damaged: {saved}")
                publish(saved, path)
        rows.pop()
        record(folder, rows)
    (folder / "manifest").rename(folder / "restored")
    print("Restored installation from", folder)


def prepare_voice(stage, changes):
    for name, expected in MODELS.items():
        path = VOICES / name
        check(path)
        if path.is_file() and digest(path) == expected:
            continue
        temp = stage / name
        subprocess.run(["curl", "-q", "--proto", "=https", "--proto-redir", "=https",
                        "-fsSL", "--retry", "3", "--max-time", "600", "-o", str(temp),
                        BASE + name], check=True)
        if digest(temp) != expected:
            raise ValueError(f"SHA-256 mismatch for {name}")
        changes[path] = temp
    env = stage / "tts-venv"
    subprocess.run(["uv", "--no-config", "venv", "--relocatable", "--python", "3.12", str(env)], check=True)
    subprocess.run(["uv", "--no-config", "pip", "install", "--python", str(env / "bin/python"),
                    "--only-binary", ":all:", "--require-hashes", "-r",
                    str(ROOT / "scripts/voice.lock")], check=True)
    changes[DATA / "tts-venv"] = env


def configure(stage, changes, hypr, hooks):
    lua = HOME / ".config/hypr/hyprland.lua"
    if hypr and lua.is_file():
        check(lua)
        text = lua.read_text()
        if "^jarvis$" not in text:
            rule = '\no.window({ class = "^jarvis$" }, { float = true, border_size = 0, no_shadow = true, no_blur = true })\n'
            lines = text.splitlines(keepends=True)
            pos = next((i for i, line in enumerate(lines) if line.strip() == "finish_keybinding_edits()"), len(lines))
            lines.insert(pos, rule)
            changes[lua] = stage / "hyprland.lua"
            changes[lua].write_text("".join(lines))
    path = HOME / ".gemini/config/hooks.json"
    if hooks and path.parent.is_dir():
        check(path)
        data = json.loads((path.read_text().strip() if path.exists() else "") or "{}")
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object in hooks.json")
        if "jarvis-companion" not in data:
            import shlex
            cmd = {"type": "command", "command": shlex.quote(str(DATA / "jarvis-hook")), "timeout": 2}
            data["jarvis-companion"] = {
                "enabled": True, "SessionStart": [cmd], "PreInvocation": [cmd],
                "PostToolUse": [{"matcher": "*", "hooks": [cmd]}], "Stop": [cmd]}
            changes[path] = stage / "hooks.json"
            changes[path].write_text(json.dumps(data, indent=2) + "\n")


def install(stage, voice, hypr, hooks):
    changes = {}
    if voice:
        prepare_voice(stage, changes)
    files = {HOME / ".local/bin/jarvis": ROOT / "build/jarvis",
             SHARE / "icons/hicolor/scalable/apps/jarvis.svg": ROOT / "pkgbuild/jarvis.svg"}
    for name in ("tts_worker.py", "mic_worker.py", "jarvis-hook"):
        files[DATA / name] = ROOT / "scripts" / name
    for dest, source in files.items():
        changes[dest] = stage / dest.name
        shutil.copyfile(source, changes[dest])
        changes[dest].chmod(0o600 if dest.suffix == ".svg" else 0o700)
    configure(stage, changes, hypr, hooks)
    for dest in changes:
        check(dest)
    (DATA / "sounds").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=STATE, prefix="backup-"))
    rows = []
    try:
        for dest, source in changes.items():
            before, after = identity(dest), identity(source)
            if before == after:
                continue
            venv = dest == DATA / "tts-venv"
            if before and dest.is_dir() != venv:
                raise ValueError(f"Unexpected destination: {dest}")
            key = str(len(rows))
            if before and not venv:
                shutil.copy2(dest, folder / key)
            rows.append(dict(path=str(dest), before=before, after=after, key=key, venv=venv))
            record(folder, rows)
            if venv:
                if before:
                    dest.rename(folder / key)
                source.rename(dest)
            else:
                publish(source, dest)
    except BaseException:
        if (folder / "manifest").exists():
            restore(folder)
        raise
    if rows:
        print("Private backup:", folder)


def main():
    os.umask(0o077)
    check(STATE)
    STATE.mkdir(parents=True, exist_ok=True)
    STATE.chmod(0o700)
    check(STATE / "lock")
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1:] == ["--rollback"]:
            latest = max(STATE.glob("backup-*/manifest"), key=lambda p: p.stat().st_mtime_ns, default=None)
            if not latest:
                sys.exit("No pending Jarvis backup.")
            restore(latest.parent)
        else:
            with tempfile.TemporaryDirectory(dir=STATE) as tmp:
                install(Path(tmp), *(bool(int(arg)) for arg in sys.argv[1:]))


if __name__ == "__main__":
    main()
