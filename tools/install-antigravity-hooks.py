#!/usr/bin/python3
"""Install metadata-only Antigravity lifecycle hooks without changing other hook groups."""
import argparse
import datetime
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

spec = importlib.util.spec_from_file_location("fishtank_installer", Path(__file__).with_name("install-claude-hooks.py"))
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)

HOOK_GROUP = "fishtank"


def _is_owned(handler, script):
    if not isinstance(handler, dict) or handler.get("type") != "command":
        return False
    try:
        parts = shlex.split(handler.get("command", ""))
    except ValueError:
        parts = []
    if len(parts) < 2 or parts[1] != str(script):
        return False
    if "--source" in parts:
        idx = parts.index("--source")
        return idx + 1 < len(parts) and parts[idx + 1] == "antigravity"
    return False


def merge_antigravity(root, script, command, remove=False):
    if not isinstance(root, dict):
        raise ValueError("hooks.json 必须为对象，未修改配置")
    for key, value in root.items():
        if not isinstance(value, dict):
            raise ValueError("hook 组结构无法安全合并，未修改配置")

    events = shared.hook.ANTIGRAVITY_EVENTS
    grouped = set(shared.hook.ANTIGRAVITY_GROUPED_EVENTS)

    if remove:
        for group_name in list(root.keys()):
            group = root[group_name]
            group_changed = False
            for event in events:
                if event not in group:
                    continue
                if event in grouped:
                    rows = group[event]
                    if not isinstance(rows, list):
                        raise ValueError("hook 结构无法安全合并，未修改配置")
                    kept_rows = []
                    for row in rows:
                        if not isinstance(row, dict) or not isinstance(row.get("hooks"), list):
                            raise ValueError("hook 结构无法安全合并，未修改配置")
                        kept_handlers = [h for h in row["hooks"] if not _is_owned(h, script)]
                        if len(kept_handlers) != len(row["hooks"]):
                            group_changed = True
                        if kept_handlers:
                            kept_rows.append(dict(row, hooks=kept_handlers))
                    if kept_rows:
                        group[event] = kept_rows
                    else:
                        group.pop(event, None)
                else:
                    handlers = group[event]
                    if not isinstance(handlers, list):
                        raise ValueError("hook 结构无法安全合并，未修改配置")
                    kept_handlers = [h for h in handlers if not _is_owned(h, script)]
                    if len(kept_handlers) != len(handlers):
                        group_changed = True
                    if kept_handlers:
                        group[event] = kept_handlers
                    else:
                        group.pop(event, None)
            if group_changed:
                remaining = [k for k in group.keys() if k != "enabled"]
                if not remaining:
                    root.pop(group_name, None)
        return root

    group = root.setdefault(HOOK_GROUP, {})
    for event in events:
        handler_obj = {"type": "command", "command": command, "timeout": 2}
        if event in grouped:
            rows = group.get(event, [])
            if not isinstance(rows, list):
                raise ValueError("hook 结构无法安全合并，未修改配置")
            kept_rows = []
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("hooks"), list):
                    raise ValueError("hook 结构无法安全合并，未修改配置")
                kept_handlers = [h for h in row["hooks"] if not _is_owned(h, script)]
                if kept_handlers:
                    kept_rows.append(dict(row, hooks=kept_handlers))
            matcher = "ask_question" if event == "PreToolUse" else ".*"
            kept_rows.append({"matcher": matcher, "hooks": [handler_obj]})
            group[event] = kept_rows
        else:
            handlers = group.get(event, [])
            if not isinstance(handlers, list):
                raise ValueError("hook 结构无法安全合并，未修改配置")
            kept_handlers = [h for h in handlers if not _is_owned(h, script)]
            kept_handlers.append(handler_obj)
            group[event] = kept_handlers
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hooks", type=Path, default=Path.home() / ".gemini/config/hooks.json")
    parser.add_argument("--app", type=Path, default=Path("/Applications/Fishtank.app"))
    parser.add_argument("--bridge", type=Path)
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    target = args.hooks.expanduser().absolute()
    if target.exists():
        target = target.resolve()
    script = Path.home() / "Library/Application Support/FishtankAntigravityHook/antigravity-hook.py"
    executable = args.app.expanduser().resolve() / "Contents/MacOS/FishtankMac"
    if args.bridge:
        bridge = args.bridge.expanduser().resolve()
        if not bridge.is_file():
            parser.error("接入配置不存在")
        connection = ["--bridge", str(bridge)]
    else:
        connection = ["--app", str(executable)]
        if not args.uninstall:
            result = subprocess.run([str(executable), "--export-agent-bridge"], capture_output=True, timeout=2)
            config = json.loads(result.stdout) if result.returncode == 0 else {}
            if not isinstance(config.get("url"), str) or not isinstance(config.get("token"), str):
                parser.error("请先启动新版 Fishtank")
    original = target.read_bytes() if target.exists() else None
    settings = json.loads(original) if original else {}
    command = shlex.join(["/usr/bin/python3", str(script), "--source", "antigravity"] + connection)
    merged = merge_antigravity(settings, script, command, remove=args.uninstall)
    output = (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode()
    if not args.uninstall:
        shared.atomic_write(script, Path(__file__).with_name("claude-hook.py").read_bytes())
    if original:
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        shared.atomic_write(target.with_name(target.name + ".fishtank-backup-" + stamp), original)
    shared.atomic_write(target, output)
    print("Fishtank Antigravity hooks 已移除，其他 hook 组已保留。" if args.uninstall else
          "Fishtank Antigravity hooks 已安装，其他 hook 组已保留。请重新打开 Antigravity 会话后生效。")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("安装未完成；请检查配置格式和文件权限。未输出私有配置。", file=sys.stderr)
        sys.exit(1)
