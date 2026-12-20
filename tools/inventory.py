#!/usr/bin/env python3
"""Find out what this computer has for the team to use.

    python tools/inventory.py             # print a summary (uses a recent result if there is one)
    python tools/inventory.py --refresh   # look again now
    python tools/inventory.py --json      # the full result as JSON

It looks for: the command-line tools of the model providers and whether they are logged in,
the compute devices (CPU, memory, NVIDIA GPUs, optional cloud options), and the skills
installed for Claude Code (personal, project and plugin skills).

It only looks. It changes nothing except its own cache, .dashboard/inventory.json.
Login tokens and API keys are never read: only whether one exists.
The summary is in the language set in team.json; --json is the same in both.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".dashboard" / "inventory.json"
CACHE_S = 10 * 60
_lock = threading.Lock()
_memory: dict | None = None

# The summary's own words, in the language set in team.json. The collected data (and --json) stays as it is.
TEXT = {
    "zh": {"providers": "模型提供方", "devices": "设备（[启用] / [停用] 来自 team.json）",
           "on": "启用", "off": "停用", "unavailable": "不可用", "note": "  注意：{note}",
           "skills": "skill：已安装 {installed} 个，已装备 {equipped} 个"},
    "en": {"providers": "Model providers", "devices": "Devices ([on] / [off] comes from team.json)",
           "on": "on", "off": "off", "unavailable": "not available", "note": "  Note: {note}",
           "skills": "Skills: {installed} installed, {equipped} equipped"},
}


def find(cmd: str) -> str | None:
    """Locate a CLI, also looking in the places Windows installers put them."""
    hit = shutil.which(cmd)
    if hit:
        return hit
    home = Path.home()
    for c in (
        Path(os.environ.get("APPDATA", "")) / "npm" / f"{cmd}.cmd",
        Path(os.environ.get("LOCALAPPDATA", "")) / cmd / "bin" / f"{cmd}.exe",
        home / ".local" / "bin" / f"{cmd}.exe",
        home / ".local" / "bin" / cmd,
        home / ".antigravity" / "bin" / f"{cmd}.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "antigravity-cli" / f"{cmd}.exe",
    ):
        if c.is_file():
            return str(c)
    return None


def run(cmd: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL, cwd=ROOT)
        return p.returncode, ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, type(e).__name__


# ---------------------------------------------------------------- providers

def _codex() -> dict:
    exe = find("codex")
    info = {"key": "codex", "label": "Codex CLI", "model": "GPT", "found": bool(exe), "ready": False, "status": "未安装"}
    if exe:
        code, out = run([exe, "login", "status"])
        first = out.splitlines()[0].strip() if out else ""
        low = first.lower()
        info["ready"] = code == 0 and "logged in" in low and "not logged in" not in low
        try:  # the model list Codex keeps for its own picker
            cache = json.loads((Path.home() / ".codex" / "models_cache.json").read_text(encoding="utf-8"))
            info["models"] = [str(m["slug"]) for m in cache.get("models", [])
                              if isinstance(m, dict) and m.get("slug") and m.get("visibility") == "list"][:30]
        except (OSError, ValueError, TypeError, AttributeError):
            info["models"] = []
        info["status"] = "已登录" if info["ready"] else "已安装，未登录（在终端运行 codex 登录）"
    return info


def _agy() -> dict:
    exe = find("agy")
    info = {"key": "agy", "label": "Antigravity CLI", "model": "Gemini", "found": bool(exe), "ready": False, "status": "未安装"}
    if exe:
        code, out = run([exe, "models"], timeout=30)
        slugs = [line.split()[0] for line in out.splitlines() if line.strip().lower().startswith("gemini")]
        info["ready"] = code == 0 and bool(slugs)
        info["models"] = slugs[:12]
        info["status"] = f"已登录，可用 {len(slugs)} 个 Gemini 模型" if info["ready"] else "已安装，未登录（在终端运行 agy 登录）"
    return info


def _claude() -> dict:
    exe = find("claude")
    return {"key": "claude", "label": "Claude Code", "model": "Claude", "found": bool(exe), "ready": bool(exe),
            "status": "已安装命令行版" if exe else "没有安装命令行版（当组长用桌面版就够；当审稿人需要命令行版）"}


def _gemini_cli() -> dict:
    exe = find("gemini")
    has_key = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    return {"key": "gemini-cli", "label": "Gemini CLI + API key", "model": "Gemini", "found": bool(exe),
            "ready": bool(exe) and has_key,
            "status": "可用" if exe and has_key else "未安装" if not exe else "已安装，没有设置 API key"}


# ---------------------------------------------------------------- devices

def _cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return " ".join(str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).split())
        except OSError:
            pass
    elif sys.platform == "darwin":
        code, out = run(["sysctl", "-n", "machdep.cpu.brand_string"], 5)
        if code == 0 and out:
            return out.splitlines()[0]
    else:
        try:
            for line in Path("/proc/cpuinfo").read_text(errors="replace").splitlines():
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine() or "CPU"


def _ram_gb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "page_total", "page_avail", "virt_total", "virt_avail", "ext")]

            st = MemoryStatus()
            st.length = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return st.total / 2**30
        elif sys.platform == "darwin":
            code, out = run(["sysctl", "-n", "hw.memsize"], 5)
            if code == 0:
                return int(out.split()[0]) / 2**30
        else:
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except Exception:
        pass
    return None


def _torch_note() -> str:
    """Why the installed PyTorch might not be able to use a GPU (without importing torch)."""
    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            v = version("torch")
        except PackageNotFoundError:
            return "这个 Python 环境里没有装 PyTorch"
        if "+cpu" in v:
            return f"这个 Python 环境里的 PyTorch（{v}）是 CPU 版，用不了 GPU；跑 GPU 实验前要换成 CUDA 版"
    except Exception:
        pass
    return ""


def devices() -> list[dict]:
    out = []
    ram = _ram_gb()
    parts = [_cpu_name(), f"{os.cpu_count() or '?'} 线程"] + ([f"内存 {ram:.0f} GB"] if ram else [])
    out.append({"id": "local-cpu", "kind": "local", "label": "本机 CPU", "detail": " · ".join(parts),
                "available": True, "default_on": True, "note": ""})

    smi = find("nvidia-smi")
    if smi:
        code, text = run([smi, "--query-gpu=index,name,memory.total", "--format=csv,noheader,nounits"], 15)
        note = _torch_note()
        for line in text.splitlines() if code == 0 else []:
            cols = [c.strip() for c in line.split(",")]
            if len(cols) == 3 and cols[0].isdigit():
                mem = f" · 显存 {int(cols[2]) / 1024:.0f} GB" if cols[2].isdigit() else ""
                out.append({"id": f"local-gpu-{cols[0]}", "kind": "local", "label": f"本机 GPU {cols[0]}",
                            "detail": cols[1] + mem, "available": True, "default_on": True, "note": note})

    out.append({"id": "colab", "kind": "cloud", "label": "Google Colab",
                "detail": "免费或订阅的云端 GPU",
                "available": True, "default_on": False,
                "note": "手动：团队把实验整理成 notebook，由你上传到 Colab 运行，再把结果放回项目。"})
    has_hf = bool(os.environ.get("HF_TOKEN")) or (Path.home() / ".cache" / "huggingface" / "token").is_file()
    out.append({"id": "hf-jobs", "kind": "cloud", "label": "Hugging Face Jobs",
                "detail": "按用量付费的云端 GPU",
                "available": has_hf, "default_on": False,
                "note": "会产生费用：即使启用，每次提交任务前组长仍会先问你。" if has_hf
                        else "没有找到 Hugging Face 登录信息（先运行 hf auth login）。"})
    return out


# ---------------------------------------------------------------- skills

def _frontmatter(path: Path) -> dict:
    """`name` and `description` from the top of a SKILL.md (a small subset of YAML is enough)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:20000]
    except OSError:
        return {}
    m = re.match(r"\ufeff?---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    lines, found, i = m.group(1).splitlines(), {}, 0
    while i < len(lines):
        km = re.match(r"^(name|description):\s*(.*)$", lines[i])
        i += 1
        if not km:
            continue
        key, value = km.group(1), km.group(2).strip()
        quote = value[:1] if value[:1] in "\"'" else ""
        if value in ("", ">", ">-", "|", "|-", ">+", "|+") or (quote and not (len(value) > 1 and value.endswith(quote))):
            block = [] if not quote else [value]
            while i < len(lines) and (quote or lines[i][:1] in " \t" or not lines[i].strip()):
                block.append(lines[i].strip())
                i += 1
                if quote and block[-1].endswith(quote):
                    break
            value = " ".join(b for b in block if b)
        if quote:
            value = value.strip(quote)
        found[key] = " ".join(value.split())
    return found


def _skill(path: Path, source: str, source_label: str, prefix: str = "") -> dict | None:
    meta = _frontmatter(path)
    name = meta.get("name") or path.parent.name
    if not re.match(r"^[\w.-]{1,80}$", name):
        return None
    desc = meta.get("description", "")
    return {"id": f"{prefix}:{name}" if prefix else name, "name": name, "source": source,
            "source_label": source_label, "path": str(path.parent), "description": desc if len(desc) <= 400 else desc[:399] + "…"}


def skills() -> list[dict]:
    home = Path.home() / ".claude"
    found: dict[str, dict] = {}

    def add(item: dict | None) -> None:
        if item and item["id"] not in found:
            found[item["id"]] = item

    for path in sorted((ROOT / ".claude" / "skills").glob("*/SKILL.md")):
        add(_skill(path, "project", "本项目"))
    for path in sorted((home / "skills").glob("*/SKILL.md")):
        add(_skill(path, "personal", "个人"))
    try:
        plugins = json.loads((home / "plugins" / "installed_plugins.json").read_text(encoding="utf-8")).get("plugins", {})
    except (OSError, ValueError):
        plugins = {}
    for key, installs in plugins.items() if isinstance(plugins, dict) else []:
        plugin = str(key).split("@")[0]
        for inst in installs if isinstance(installs, list) else []:
            base = Path(str(inst.get("installPath", "")))
            if not base.is_dir():
                continue
            declared = (inst.get("entryDeclarations") or {}).get("skills") or []
            paths = [base / str(d) / "SKILL.md" for d in declared] or sorted(base.glob("skills/*/SKILL.md"))
            for path in paths:
                if path.is_file():
                    add(_skill(path, "plugin", f"插件 {plugin}", plugin))
    return sorted(found.values(), key=lambda s: (s["source"] != "plugin", s["id"].lower()))


# ---------------------------------------------------------------- everything

def collect() -> dict:
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(f) for f in (_claude, _codex, _agy, _gemini_cli)]
        dev, sk = pool.submit(devices), pool.submit(skills)
        providers = [j.result() for j in jobs]
    try:
        free = shutil.disk_usage(ROOT).free / 2**30
    except OSError:
        free = None
    return {"ts": time.time(), "providers": providers, "devices": dev.result(), "skills": sk.result(),
            "disk_free_gb": round(free, 1) if free is not None else None,
            "python": platform.python_version(), "os": f"{platform.system()} {platform.release()}"}


def get(refresh: bool = False) -> dict:
    """The inventory, from memory or the cache file when it is recent enough."""
    global _memory
    with _lock:
        now = time.time()
        if not refresh:
            if _memory and now - _memory["ts"] < CACHE_S:
                return _memory
            try:
                cached = json.loads(CACHE.read_text(encoding="utf-8"))
                if now - cached["ts"] < CACHE_S:
                    _memory = cached
                    return cached
            except (OSError, ValueError, KeyError, TypeError):
                pass
        _memory = collect()
        try:
            CACHE.parent.mkdir(exist_ok=True)
            CACHE.write_text(json.dumps(_memory, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
        return _memory


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true", help="look again instead of using a recent result")
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    args = ap.parse_args()
    inv = get(args.refresh)
    if args.json:
        print(json.dumps(inv, ensure_ascii=False, indent=2))
        return 0
    import team_config
    cfg = team_config.load()
    language = "en" if cfg.get("language") == "en" else "zh"
    t = TEXT[language]
    if language == "en":
        try:
            import i18n  # the dashboard's English for the statuses, labels and notes collected above
            inv = i18n.translate(inv)
        except Exception:  # noqa: BLE001 - without it the summary is still useful, partly in Chinese
            pass
    print(t["providers"])
    for p in inv["providers"]:
        print(f"  {p['label']:<24}{p['status']}")
    print(t["devices"])
    for d in inv["devices"]:
        state = t["on"] if team_config.device_enabled(cfg, d) else t["off"] if d["available"] else t["unavailable"]
        print(f"  [{state}] {d['label']}: {d['detail']}" + (t["note"].format(note=d["note"]) if d["note"] else ""))
    equipped = cfg["skills"]["equipped"]
    print(t["skills"].format(installed=len(inv["skills"]), equipped=len(equipped)))
    for s in equipped:
        print(f"  {s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
