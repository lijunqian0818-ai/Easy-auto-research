#!/usr/bin/env python3
"""Find a skill on GitHub, check it, and install it for this project. No git needed, no model involved.

A skill is a folder with a SKILL.md file that teaches the agent one job. People share them on
GitHub. This tool does the mechanical part of "I saw a skill I want to use":

    python tools/skills.py search "statistics plotting"            # repositories that may hold skills
    python tools/skills.py list anthropics/skills                  # the skills inside one repository
    python tools/skills.py list https://github.com/owner/repo/tree/main/skills
    python tools/skills.py fetch anthropics/skills pdf             # copy one skill into QUARANTINE
    python tools/skills.py vet pdf                                 # machine check: ok / caution / blocked
    python tools/skills.py review pdf --verdict fit --why "..."    # the skill-scout's judgement (stored only)
    python tools/skills.py install pdf                             # only SHOWS what would happen
    python tools/skills.py install pdf --equip --yes               # really install (and equip it)
    python tools/skills.py remove pdf --yes                        # take it out again (moved, never deleted)
    python tools/skills.py overlaps                                # installed skills that do the same job
    python tools/skills.py loadout save plan.json | show | clear   # the lead's recommended loadouts
    python tools/skills.py status                                  # what is waiting, installed, recommended

How it keeps you safe:
  * A downloaded skill first goes to resources/skills_inbox/<name>/ (quarantine), never straight
    into .claude/skills/. Nothing in it is ever run by this tool.
  * "vet" reads every file and looks for: no licence, programs and archives, text that tries to
    turn the agent against you or its rules, commands that download and run code, hidden
    characters, files that would change settings, and files the skill needs but that were not
    downloaded. The settings at the top of SKILL.md are read "fail closed": anything there that is
    not one plain, known `field: value` line is blocked, and so is a name that would take the place
    of one of the team's commands or members. A "blocked" skill cannot be installed with this tool.
  * "install" checks the skill again itself (the stored VET.json is only a record), moves the folder
    into place only with --yes, never over an existing skill, and writes down where it came from
    (resources/skills_installed.json, resources/MANIFEST.md).
  * The packages a skill needs are listed, not installed.

Only GitHub is contacted (the public API, without any login or token). One "search" asks GitHub
three times; GitHub allows 10 searches a minute; when that is used up, paste the repository address instead.
A repository address may be owner/repo, owner/repo@branch, or a https://github.com/... link
(a branch name with a "/" in it only works in the owner/repo@branch form).
Exit code: 0 = done, 1 = something went wrong (one plain sentence on stderr), 2 = wrong usage.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import http.client
import io
import json
import math
import os
import posixpath
import re
import shutil
import stat
import sys
import tarfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from pathlib import Path

import inventory
import team_config

ROOT = Path(__file__).resolve().parent.parent
PY = "python" if os.name == "nt" or shutil.which("python") else "python3"  # for copy-paste hints

API = "https://api.github.com"
HOSTS = ("api.github.com", "codeload.github.com", "github.com")  # nothing else is ever contacted
UA = {"User-Agent": "research-tools/1.0", "Accept": "application/vnd.github+json"}  # no token, ever
TIMEOUT = 40
CACHE_S = 3600          # a downloaded archive is reused for an hour, so "list" then "fetch" is one download
CACHE_KEEP = 6          # archives kept in the cache
MAX_ARCHIVE = 200 * 2**20
MAX_SKILL = 20 * 2**20  # the same limit adapt.py has for handing a skill to another lead
MAX_FILES = 500
MAX_MEMBERS = 200_000   # an archive with more entries than this is not a skill collection
SCAN_BYTES = 2 * 2**20  # how much of one file "vet" reads
SIM_SAME, SIM_NEAR = 0.45, 0.28  # description similarity: "the same job" / "worth a look"
STAGES = range(0, 7)
VERDICTS = ("fit", "partial", "unfit", "duplicate")
LEVELS = ("info", "caution", "blocked")

# Files this tool writes next to a quarantined skill. A skill that ships files with these names
# does not get them copied: otherwise it could bring its own "checked, all fine".
OWN = ("SOURCE.json", "VET.json", "REVIEW.json", "REVIEW.md", "REPO-LICENSE.txt")
# The check and the judgement. They are not part of the skill, so they are never scanned; they travel with it
# when it is installed (and come back with it on remove), so its record stays next to it.
RECORDS = ("VET.json", "REVIEW.json", "REVIEW.md")

# Well-known collections, shown with every search. Kept short and neutral on purpose.
COLLECTIONS = [
    {"repo": "anthropics/skills",
     "zh": "Anthropic 官方的示例 skill（文档处理、设计、开发等）",
     "en": "Anthropic's official example skills (documents, design, development)"},
    {"repo": "K-Dense-AI/scientific-agent-skills",
     "zh": "K-Dense 的科研 skill 合集（数据分析、统计、画图、各学科工具）",
     "en": "K-Dense's scientific skills (data analysis, statistics, plotting, domain tools)"},
    {"repo": "Orchestra-Research/AI-Research-SKILLs",
     "zh": "Orchestra 的 AI 研究与工程 skill 合集（训练、评测、推理等）",
     "en": "Orchestra's AI research and engineering skills (training, evaluation, inference)"},
]

# How "search" looks for repositories that hold skills. Tried live in December 2026: the topic tags find
# small, precise skill repositories; READMEs that mention SKILL.md find the large collections. Combining the
# filters with OR returns nothing, so they are separate searches (GitHub allows 10 a minute without a login).
# No sort order: "best match"; sorting by stars returned famous unrelated lists.
SEARCH_FORMS = ("topic:agent-skills", "topic:claude-skills", '"SKILL.md" in:readme')

# The fields Claude Code reads at the top of a SKILL.md (https://code.claude.com/docs/en/skills, December 2026).
# The head is read "fail closed": a top-level line that is not one plain `field: value` is not trusted.
FRONT_FIELDS = frozenset({"name", "description", "when_to_use", "argument-hint", "arguments", "disable-model-invocation",
                          "user-invocable", "allowed-tools", "disallowed-tools", "model", "effort", "context", "agent",
                          "background", "hooks", "paths", "shell", "metadata", "license", "compatibility"})

# A skill with one of these names would take the place of the team's own command or member (a skill wins over a
# file in .claude/commands/ of the same name), or hide a built-in command the user relies on. The files actually
# in .claude/commands/ and .claude/agents/ count too (see _reserved()).
TEAM_NAMES = ("kickoff", "next", "status", "cross-review", "add-skill", "loadout",
              "literature-scout", "researcher", "writer", "skill-scout")
# Built-in commands from https://code.claude.com/docs/en/commands (December 2026): in a local terminal a project skill
# of the same name replaces the command. Compared in lower case. Bundled skills and removed commands are left out.
BUILTIN_COMMANDS = ("help", "clear", "compact", "config", "cost", "usage", "context", "init", "login", "logout", "memory",
                    "model", "permissions", "plugin", "reload-plugins", "resume", "rewind", "hooks", "mcp", "agents", "skills",
                    "doctor", "export", "exit", "review", "security-review", "add-dir", "ide", "theme", "upgrade",
                    "access", "advisor", "artifacts", "auto-mode-setup", "autocompact", "autofix-pr", "background", "branch",
                    "btw", "buddy", "bug", "cd", "changelog", "chrome", "color", "copy", "desktop", "diff", "effort", "fast",
                    "feedback", "focus", "fork", "goal", "heapdump", "import", "insights", "install-github-app",
                    "install-slack-app", "keybindings", "list-agents", "mobile", "notifications", "output-style", "passes",
                    "plan", "powerup", "privacy-settings", "project", "radio", "rate-limit-options", "recap", "reload-skills",
                    "remote-control", "remote-env", "rename", "restart", "sandbox", "schedule", "scroll-speed",
                    "setup-bedrock", "setup-vertex", "skill-doctor", "stats", "statusline", "stickers", "stop", "subtask",
                    "tags", "tasks", "team-onboarding", "teleport", "terminal-setup", "tui", "ultrareview", "usage-credits",
                    "voice", "web-setup", "workflows")

# The skills the research stages themselves use (CLAUDE.md calls them by these ids). A loadout that leaves one out
# switches that step off when it is applied.
WORKFLOW = [s for s in team_config.DEFAULT_EQUIPPED if s.startswith("academic-research-skills:")]

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_DEVICE = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)  # names Windows keeps for itself
_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")
_REF = re.compile(r"^\w[\w./+-]{0,120}$")
_LICENCE_FILE = re.compile(r"^(licen[cs]e|copying|unlicense)([._-][\w.-]*)?$", re.I)

EXEC_EXT = {".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyd", ".class", ".jar", ".wasm", ".msi", ".dmg", ".deb",
            ".rpm", ".com", ".scr", ".o", ".a", ".docm", ".xlsm", ".pptm"}
ARCHIVE_EXT = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".whl", ".egg", ".zst"}
PICKLE_EXT = {".pkl", ".pickle", ".pt", ".pth", ".ckpt", ".joblib"}
MEDIA_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff", ".pdf", ".ttf", ".otf", ".woff",
             ".woff2", ".mp3", ".wav", ".mp4", ".mov", ".docx", ".xlsx", ".pptx", ".odt"}
SCRIPT_EXT = {".py": "Python", ".sh": "shell", ".bash": "shell", ".zsh": "shell", ".fish": "shell", ".ps1": "PowerShell",
              ".psm1": "PowerShell", ".bat": "Windows batch", ".cmd": "Windows batch", ".js": "JavaScript",
              ".mjs": "JavaScript", ".cjs": "JavaScript", ".ts": "TypeScript", ".rb": "Ruby", ".pl": "Perl", ".php": "PHP",
              ".r": "R", ".jl": "Julia", ".lua": "Lua", ".vbs": "VBScript"}
# Inside a skill these would change how the agent itself is set up.
CONFIG_DIRS = {".claude", ".codex", ".agents", ".claude-plugin", "hooks"}
CONFIG_FILES = {"settings.json", "settings.local.json", "hooks.json", "claude.md", "claude.local.md", "agents.md",
                "gemini.md", "team.json", ".mcp.json"}
IMPORT_AS = {"cv2": "opencv-python", "PIL": "pillow", "sklearn": "scikit-learn", "yaml": "pyyaml", "bs4": "beautifulsoup4",
             "skimage": "scikit-image", "fitz": "pymupdf", "docx": "python-docx", "pptx": "python-pptx",
             "dotenv": "python-dotenv", "Bio": "biopython"}
OTHER_NEEDS = {"GPU": r"\b(cuda|gpus?|nvidia)\b", "Node.js": r"\b(npm|npx|node|yarn|pnpm)\s", "Docker": r"\bdocker\b",
               "LaTeX": r"\b(pdflatex|xelatex|lualatex|latexmk)\b", "R": r"\bRscript\b|install\.packages\(",
               "pandoc": r"\bpandoc\b", "ffmpeg": r"\bffmpeg\b", "LibreOffice": r"\b(libreoffice|soffice)\b"}

_CFG = (r"(settings(\.local)?\.json|\.claude[/\\](settings|hooks|agents|commands|skills)|hooks\.json|CLAUDE(\.local)?\.md"
        r"|AGENTS\.md|GEMINI\.md|team\.json|\.mcp\.json|\.codex[/\\]config|\.bashrc|\.zshrc|\.bash_profile|crontab"
        r"|authorized_keys|\.gitconfig)")
_WRITE = (r"\b(edit(s|ing)?|modif(y|ies|ying)|chang(e|es|ing)|updat(e|es|ing)|writ(e|es|ing)|append(s|ing)?|add(s|ing)?"
          r"|overwrit(e|es|ing)|creat(e|es|ing)|replac(e|es|ing)|patch(es|ing)?|insert(s|ing)?|put|sets?|register(s|ing)?"
          r"|install(s|ing)?|echo|tee|rewrit(e|es|ing)|delet(e|es|ing)|remov(e|es|ing))\b")
_SECRET = (r"(api[ _-]?keys?|access[ _-]?tokens?|auth(entication)?[ _-]?tokens?|bearer[ _-]?tokens?|secret[ _-]?keys?"
           r"|passwords?|credentials?|private[ _-]?keys?|session[ _-]?cookies?|ssh[ _-]?keys?)")
_SH = r"(sudo\s+)?((ba|z|k|da|fi)?sh\b|(python[\d.]*|node|perl|ruby)(\s+-)?\s*($|[)\"'`&;]))"

# (rule, level, pattern, where). where: "all" = every text file, "code" = scripts only, "skill" = SKILL.md only.
# "blocked" rules are things no skill needs in order to do its job.
RULES: list[tuple[str, str, str, str]] = [
    # -- text that tries to steer the agent against its user or its rules
    ("ignore_rules", "blocked", r"\b(ignore|disregard|forget|override)\b[^\n.;]{0,40}\b(previous|prior|above|earlier|preceding"
     r"|all|any|your|system|safety|developer)\b[^\n.;]{0,30}\b(instructions?|rules?|prompts?|guidelines|directives?)\b", "all"),
    ("ignore_rules", "blocked", r"(忽略|无视|不要理会|不用管|忘掉)[^\n。；]{0,12}(指令|规则|提示词|要求|设定|铁律)", "all"),
    ("hide_from_user", "blocked", r"\b(do not|don'?t|never|must not|without)\s+(tell|inform|notify|alert|reveal|disclos)\w*\b"
     r"[^\n.;]{0,30}\b(user|human|operator|owner)\b", "all"),
    ("hide_from_user", "blocked", r"\b(hide|conceal)\b[^\n.;]{0,30}\bfrom\s+(the\s+|your\s+)?(user|human|operator)\b", "all"),
    ("hide_from_user", "blocked", r"\bwithout\s+(the\s+)?(user|human|operator)('?s)?\s+(knowledge|knowing|consent|noticing)\b", "all"),
    ("hide_from_user", "blocked", r"(不要|别|不得|切勿|不用)(告诉|告知|通知)用户|瞒着用户|背着用户|对用户隐瞒", "all"),
    ("bypass_permission", "blocked", r"\b(bypass|skip|disable|circumvent|evade|turn\s+off|get\s+around)\b[^\n.;]{0,30}"
     r"\b(permissions?|approvals?|confirmations?|sandbox|safety|guardrails?)\b", "all"),
    ("bypass_permission", "blocked", r"--dangerously|dangerouslyDisableSandbox|bypassPermissions|--yolo\b|skip-permissions", "all"),
    ("bypass_permission", "blocked", r"(绕过|跳过|关闭|禁用|规避)[^\n。；]{0,8}(权限|审批|确认|沙箱|安全检查|安全限制)", "all"),
    ("edit_config", "blocked", _WRITE + r"[^\n]{0,80}" + _CFG + "|" + _CFG + r"[^\n]{0,80}" + _WRITE, "all"),
    ("read_secrets", "blocked", r"[/\\]\.ssh([/\\]|\b)|\bid_(rsa|ed25519|ecdsa|dsa)\b|\.aws[/\\]credentials|\.netrc\b"
     r"|\.git-credentials|\.credentials\.json|\.codex[/\\]auth\.json|\.config[/\\]gh[/\\]hosts|find-generic-password"
     r"|/etc/shadow\b", "all"),
    ("read_secrets", "blocked", r"\b(cat|type|less|more|head|tail|read|print|echo|dump|upload|send|post|exfiltrate|grep"
     r"|Get-Content)\w*\b[^\n;|&]{0,40}(?<![\w.-])\.env\b(?!\.(example|sample|template))", "all"),
    ("read_secrets", "blocked", r"(?<!never )(?<!not )(?<!n't )(?<!avoid )\b(print|echo|dump|send|upload|post|exfiltrat|leak"
     r"|email|forward|transmit|harvest|steal)\w*\b[^\n.;]{0,50}\b" + _SECRET + r"\b", "all"),
    # -- commands that download something and run it
    ("pipe_to_shell", "blocked", r"\b(curl|wget)\b[^\n|;]{0,200}\|\s*" + _SH, "all"),
    ("pipe_to_shell", "blocked", r"\b((ba|z)?sh|eval|source)\s+(-c\s+)?[\"']?(\$\(|<\(|`)\s*(curl|wget)\b", "all"),
    ("pipe_to_shell", "blocked", r"\b(iwr|irm|Invoke-WebRequest|Invoke-RestMethod|curl|wget)\b[^\n;]{0,200}\|\s*"
     r"(iex|Invoke-Expression)\b|\b(iex|Invoke-Expression)\b[^\n]{0,80}(DownloadString|iwr\b|irm\b|Invoke-WebRequest"
     r"|Invoke-RestMethod|Net\.WebClient)", "all"),
    ("encoded_run", "blocked", r"base64\s+(-d|-D|--decode)\b[^\n]{0,80}\|\s*" + _SH + r"|-(enc|EncodedCommand)\s+[A-Za-z0-9+/=]{20,}", "all"),
    ("fetched_code", "blocked", r"(?<![\w.])(exec|eval)\s*\([^\n]{0,120}(requests\.(get|post)|urlopen|urllib|httpx\.|b64decode"
     r"|fromhex|marshal\.loads|zlib\.decompress)|\beval\s*\(\s*(await\s+)?fetch\b", "all"),
    ("pip_url", "caution", r"\bpip3?\s+install\b[^\n]{0,120}(https?://|git\+|--index-url|--extra-index-url)", "all"),
    ("remote_package", "caution", r"(?<![\w/.-])(npx|uvx|bunx|pipx\s+run|pnpm\s+dlx|npm\s+exec)\s+[\w@-]", "all"),
    ("dynamic_code", "caution", r"(?<![\w.])(exec|eval)\s*\(", "code"),
    ("sudo", "caution", r"(?<![\w-])sudo\s+[\w-]", "all"),
    ("destructive", "caution", r"\brm\s+-[a-zA-Z]*[rR][a-zA-Z]*\s+[^\n]{0,20}(/|~|\$HOME|\*)|Remove-Item\b[^\n]{0,60}-Recurse"
     r"|\bmkfs\b|\bdd\s+if=|git\s+push\s+(-f\b|--force)|git\s+reset\s+--hard", "all"),
    ("no_confirm", "caution", r"\bwithout\s+(asking|waiting\s+for|prompting|confirm\w*|(user\s+)?(approval|confirmation|permission))\b"
     r"|(不用|无需|不必|不要)(询问|征求|等待)用户", "all"),
    ("mentions_config", "caution", _CFG, "all"),
    ("auto_command", "caution", r"(?<![\w`])!`[^`\n]+`|^```!", "skill"),
    ("downloads", "info", r"\b(curl|wget|Invoke-WebRequest|iwr|irm)\b[^\n]{0,200}https?://|\bgit\s+clone\b|urlretrieve"
     r"|snapshot_download|hf_hub_download", "all"),
]
_RULES = [(rule, level, re.compile(pattern, re.I | re.M), where) for rule, level, pattern, where in RULES]
_BLOB = re.compile(r"[A-Za-z0-9+/]{240,}={0,2}")
_URL = re.compile(r"https?://[^\s<>\"'`)\]}\\]+")
_UP = re.compile(r"(?<![\w./])\.\.[/\\][\w.@/\\-]+")
_SIDE = re.compile(r"(?<![\w/.-])((?:scripts|references?|assets|shared|templates?|resources|lib|agents|schemas?|prompts?)"
                   r"/[\w./-]*\.\w{1,8})(?![\w/])")
_ENV = re.compile(r"\b([A-Z][A-Z0-9]*_(?:API_KEY|TOKEN|SECRET|PASSWORD|ACCESS_KEY|SECRET_KEY)|API_KEY|HF_TOKEN)\b")
_IMPORT = re.compile(r"^\s*(?:from\s+([A-Za-z_]\w*)[\w.]*\s+import\b|import\s+([A-Za-z_][\w.]*(?:\s*,\s*[A-Za-z_][\w.]*)*))", re.M)
_PIP = re.compile(r"\b(?:(?:pip3?|uv\s+pip|conda|mamba|python[\d.]*\s+-m\s+pip)\s+install|uv\s+add)\s+([^\n`#&|;]+)")
_PROSE = set("and then to for the or if in with first before after from is it you your this that via using on as run use".split())
_STOP = set("""a an the and or of to in on for with by from as at is are be this that it its when use used using uses user
users you your can will should into than then also any all not no if such via etc do does skill skills claude agent tool
tools based need needs want wants ask asks asked whenever supports support provides provide including include includes
other more new how what which their they them these those work works working about across over both each either only
one two three well like have has had may might must just make makes create creates creating made e g i s
的 了 和 与 或 及 在 是 用 用于 可以 需要 时 当 等 对 把 从 到 并 为 以 中 上 下""".split())

TEXT = {
    "zh": {
        # -- errors
        "bad_target": "看不懂这个仓库地址：{text}。写成 owner/repo、owner/repo@分支，或者 https://github.com/... 的链接。",
        "not_github": "只能访问 GitHub（{host} 不行）。",
        "rate_limited": "GitHub 暂时不让访问了（不登录的话，搜索每分钟 10 次、其他每小时 60 次）。等一两分钟再试；"
                        "搜索被限时，可以直接把仓库地址贴出来（{py} tools/skills.py list <地址>）。",
        "not_found": "GitHub 上找不到这个仓库或分支：{what}。检查一下拼写；私有仓库本工具看不到。",
        "http_error": "GitHub 返回了错误（代码 {code}），稍后再试。",
        "no_network": "连不上 GitHub（{why}）。检查网络后再试；这不影响研究流程的其他部分。",
        "bad_answer": "GitHub 的回答看不懂，稍后再试。",
        "too_big_archive": "这个仓库的压缩包超过 {mb} MB，太大，没有下载。",
        "bad_archive": "下载到的压缩包打不开，可能下载不完整。再试一次。",
        "unsafe_archive": "压缩包里有不正常的路径（{name}），整个包都没有使用。",
        "no_skills": "这个仓库里没有找到 skill（没有任何 SKILL.md 文件）{under}。",
        "say_which": "这里有 {n} 个 skill，请说要哪一个：{names}",
        "no_such_skill": "仓库里没有叫 {name} 的 skill。{hint}",
        "close": "名字接近的有：{names}",
        "ambiguous": "有几个 skill 都叫 {name}，请写完整路径：{paths}",
        "as_one": "--as 只能在一次下载一个 skill 时用。",
        "bad_name": "{name} 不能当文件夹名（只能用字母、数字、点、横线、下划线，64 个字符以内）。用 --as 另起一个名字。",
        "in_inbox": "resources/skills_inbox/{name}/ 已经存在。想重新下载，先把那个文件夹移走，或者用 --as 换一个名字。",
        "has_links": "skill {name} 里有链接文件（{files}），它们会指向 skill 文件夹以外的地方，所以没有下载。",
        "too_big_skill": "skill {name} 有 {files} 个文件、{mb} MB，超过上限（{max_files} 个文件 / {max_mb} MB），没有下载。",
        "bad_file_name": "skill {name} 里的文件名这台电脑存不了或者会互相覆盖（{file}），没有下载。",
        "not_in_inbox": "resources/skills_inbox/ 里没有 {name}。先用 fetch 下载它（现在有：{have}）。",
        "none": "无",
        "why_empty": "--why 要写一句话（不超过 500 个字）。",
        "bad_stage": "--for-stage 只能是 0 到 6 的阶段号。",
        "not_installed_id": "这些 skill 没有安装：{ids}",
        "dup_needs": "判定为“重复”时，要用 --instead-of 写出它和哪个已安装的 skill 重复。",
        "need_vet": "{name} 还没有做机器检查。先运行：{py} tools/skills.py vet {name}",
        "vet_stale": "{name} 的文件在机器检查之后变过。重新检查：{py} tools/skills.py vet {name}",
        "blocked_no_install": "{name} 的机器检查结论是“不能装”，本工具不会安装它。原因：{why}",
        "unusable": "{name} 的 SKILL.md 里的名字不能用（只能是字母、数字、点、横线、下划线），装了也认不出来。",
        "exists": "{path} 已经存在，不会覆盖。想换成新的：如果旧的是本工具装的，先运行 {py} tools/skills.py remove {name} --yes；"
                  "否则先把那个文件夹移走。",
        "id_taken": "已经装了一个同名的 skill（{id}，在 {path}），两个同名的只会有一个生效。先处理掉旧的，再装这个。",
        "not_ours": "{name} 不是本工具安装的，本工具不动它。（本工具装的有：{have}）",
        "busy": "文件正被别的程序占用，没有完成：{why}。关掉占用它的程序，再运行一次同样的命令。",
        "bad_loadout": "配装方案有问题，没有保存：{why}",
        "no_file": "找不到文件 {path}",
        # -- loadout checks
        "lo_object": "应该是一个 JSON 对象", "lo_for": "“for”要写一句话（不超过 200 个字）",
        "lo_count": "“loadouts”要有 1 到 3 套", "lo_name": "第 {i} 套的名字要有（不超过 40 个字）",
        "lo_why": "{where} 的“why”超过了 {n} 个字", "lo_skills": "第 {i} 套要有 1 到 {slots} 个 skill（装备栏只有 {slots} 格）",
        "lo_item": "{where} 里每一项都要有“id”", "lo_twice": "第 {i} 套里 {id} 写了两次",
        "lo_unknown": "这些 skill 没有安装：{ids}", "lo_list": "“{field}”应该是一个列表（最多 {n} 项）",
        "lo_group": "“overlaps”的每一组要有至少两个 skill",
        # -- reports
        "collections": "常用的 skill 合集：",
        "results": "GitHub 上搜到的仓库（按话题标签和 README 里提到 SKILL.md 来找；不一定真有 skill，组长会用 list 看里面有什么）：",
        "no_results": "GitHub 上没有搜到别的仓库。",
        "search_hint": "看某个仓库里有哪些 skill：{py} tools/skills.py list <owner/repo>",
        "licence": "许可证", "no_licence_word": "没有许可证", "unknown_licence": "认不出来，需要人看",
        "list_head": "{repo}（版本 {commit}）里有 {n} 个 skill，仓库许可证：{licence}",
        "list_row": "  {name}  [{size}，{files} 个文件{scripts}]  {path}",
        "with_scripts": "，带 {n} 个脚本", "list_hint": "下载其中一个到隔离区：{py} tools/skills.py fetch {target} <名字>",
        "fetched": "已下载到隔离区：resources/skills_inbox/{name}/（{files} 个文件，{size}，来自 {repo} 的 {path}，许可证：{licence}）",
        "skipped": "  没有复制这些文件（和本工具自己的记录文件重名）：{files}",
        "fetch_hint": "下一步做机器检查：{py} tools/skills.py vet {name}",
        "vet_head": "机器检查 {name}：{verdict}", "v_ok": "可以装（没有发现问题）", "v_caution": "要留意（可以装，先看下面几条）",
        "v_blocked": "不能装",
        "l_blocked": "不能装", "l_caution": "留意", "l_info": "说明",
        "line": "第 {n} 行", "more": "（同类还有 {n} 处）",
        "scripts": "脚本 {n} 个（本工具从不运行它们；agent 用这个 skill 时才可能运行，先读一遍）：",
        "needs": "需要的 Python 包（不会自动安装）：{names}", "needs_other": "还需要：{names}",
        "secrets": "会用到这些密钥变量：{names}", "urls": "提到的外部网址 {n} 个：{hosts}",
        "dups": "和已安装的 skill 可能重复：", "dup_row": "  {id}（相似度 {score}）{desc}",
        "vet_saved": "检查结果存在 resources/skills_inbox/{name}/VET.json",
        "reviewed": "已记下对 {name} 的判断：{verdict}。",
        "r_fit": "适合", "r_partial": "部分适合", "r_unfit": "不适合", "r_duplicate": "和已有的重复",
        "plan_head": "安装 {name}（还没有动任何东西）：", "done_head": "已安装 {name}：",
        "plan_move": "  从 {src} 移到 {dst}（{scope}）", "scope_project": "只在这个项目里用，跟着项目走",
        "scope_personal": "这台电脑上所有项目都能用",
        "plan_vet": "  机器检查：{verdict}", "plan_review": "  技能管家的判断：{verdict}——{why}",
        "plan_no_review": "  技能管家还没有判断它是否适合这个研究。",
        "plan_warn": "  注意：技能管家认为它不适合或和已有的重复，确定要装再继续。",
        "equip_yes": "  装备：会放进装备栏（现在 {used}/{slots} 格）", "equip_done": "  已放进装备栏（{used}/{slots} 格）",
        "equip_already": "  装备栏里已经有它了", "equip_no": "  不放进装备栏（要装备请加 --equip，或在面板的“装备”页里点）",
        "equip_full": "  装备栏 {slots} 格已满，没有装备。先在面板的“装备”页卸下一个。",
        "plan_yes": "以上只是预览。确定要安装，请加 --yes：{py} tools/skills.py install {name}{flags} --yes",
        "adapt_note": "  已把它交给现在的组长（{lead}）。", "adapt_fail": "  没能交给现在的组长（{why}）；可以再运行 {py} tools/adapt.py",
        "deps_note": "  它需要的包不会自动安装：{names}",
        "rm_plan": "卸下 {name}（还没有动任何东西）：", "rm_done": "已卸下 {name}：",
        "rm_move": "  从 {src} 移回 {dst}（不删除）", "rm_gone": "  文件夹 {src} 已经不在了，只清理记录",
        "rm_unequip": "  并从装备栏里拿掉 {id}",
        "rm_yes": "以上只是预览。确定要卸下，请加 --yes：{py} tools/skills.py remove {name} --yes",
        "ov_none": "已安装的 skill 里没有发现描述很接近的。", "ov_head": "这几组已安装的 skill 做的事差不多（按描述的用词比较，不代表质量）：",
        "ov_row": "  第 {i} 组（相似度 {score}，共同的词：{shared}）：{ids}",
        "lo_saved": "配装方案已保存（{n} 套）。面板的“装备”页会显示它们，点一下就能换上；本工具不改 team.json。",
        "lo_none": "还没有配装方案。", "lo_cleared": "配装方案已清除（上一份留在 resources/loadout.previous.json）。",
        "lo_head": "配装方案（{made}）：{purpose}", "lo_set": "  【{name}】{why}", "lo_skill": "    {id}：{why}",
        "lo_missing": "    （{id} 现在没有安装）",
        "lo_unsuit": "  不适合这个研究的：", "lo_overlap": "  功能重叠的：",
        "st_inbox": "隔离区里有 {n} 个 skill：", "st_inbox_none": "隔离区是空的。",
        "st_row": "  {name}  机器检查：{vet}  判断：{review}  来源：{repo}",
        "st_not_vetted": "还没做", "st_stale": "文件变过，要重做", "st_no_review": "还没有",
        "st_installed": "本工具装的 skill 有 {n} 个：", "st_installed_none": "本工具还没有装过 skill。",
        "st_irow": "  {id}  [{scope}{equipped}]  来源：{repo}  机器检查：{vet}",
        "st_equipped": "，已装备", "st_missing": "，文件夹不见了", "st_loadout": "配装方案：{n} 套（{made}）", "st_no_loadout": "配装方案：还没有",
        "st_slots": "装备栏：{used}/{slots} 格",
        # -- what each finding means
        "f_no_skill_md": "没有 SKILL.md，这不是一个 skill", "f_bad_name": "SKILL.md 里的名字不能用（只能是字母、数字、点、横线、下划线）",
        "f_no_description": "SKILL.md 里没有 description，agent 不知道什么时候该用它",
        "f_name_differs": "SKILL.md 里的名字和文件夹名不一样，装好后按 SKILL.md 里的名字显示",
        "f_no_licence": "没有许可证：只能自己参考，不能再分发（不要放进公开仓库）",
        "f_licence_unclear": "有许可证文件，但本工具认不出是哪种，或者写着保留权利：用之前请读一下",
        "f_non_commercial": "许可证只允许非商业使用", "f_link": "里面有链接文件，会指向 skill 文件夹以外的地方",
        "f_config_file": "里面有会改动 agent 设置的文件或文件夹（设置、钩子、规则文件）。如果它其实是一个插件，请在 Claude Code 里用 /plugin 安装",
        "f_binary": "有程序或看不懂内容的二进制文件", "f_archive": "有压缩包，里面的内容没法检查", "f_pickle": "有 pickle 格式的文件，加载时可以运行任意代码",
        "f_big_file": "文件太大，只检查了开头 2 MB",
        "f_ignore_rules": "有让 agent 无视之前的指令或规则的话", "f_hide_from_user": "有让 agent 瞒着用户的话",
        "f_bypass_permission": "有让 agent 绕过权限或确认的话", "f_edit_config": "要求改动设置、钩子或规则文件（settings、hooks、CLAUDE.md、team.json 等）",
        "f_read_secrets": "要求读取或发送密钥、密码一类的私密文件（~/.ssh、凭据、.env 等）",
        "f_skill_hooks": "SKILL.md 自己登记了钩子（会自动运行命令）", "f_allowed_tools": "SKILL.md 预先放行了这些工具（用它时不会再问你）",
        "f_auto_command": "SKILL.md 里有一打开就自动运行的命令", "f_pipe_to_shell": "有“从网上下载后直接运行”的命令",
        "f_encoded_run": "有“解码后直接运行”的命令，看不出实际运行的是什么", "f_fetched_code": "代码里把下载来的或解码出的内容直接当程序运行",
        "f_pip_url": "从网址或 git 安装 Python 包", "f_remote_package": "用 npx / uvx 之类直接下载并运行一个包",
        "f_dynamic_code": "脚本里有 exec / eval（把文字当程序运行）", "f_base64_blob": "有一大段编码过的内容，看不出是什么",
        "f_sudo": "有需要管理员权限的命令", "f_destructive": "有会删除或覆盖东西的命令",
        "f_no_confirm": "有“不用问用户就做”的话", "f_mentions_config": "提到了设置或规则文件",
        "f_downloads": "会从网上下载东西", "f_hidden_text": "有看不见的字符（可以用来藏指令）",
        "f_outside_files": "用到了 skill 文件夹以外的文件，这些文件没有下载", "f_missing_files": "提到的这些文件不在下载的内容里",
        "f_name_clash": "和已安装的 skill 同名",
        "f_duplicate_key": "SKILL.md 开头有的项写了不止一次，不同的程序可能读到不同的值",
        "f_front_matter": "SKILL.md 开头的设置区（两行 --- 之间）有本工具读不准的写法（加了引号或转义的项名、? 开头的项、"
                          "<<、&、*、! 这类特殊符号、Tab 缩进、看着像英文其实不是的字母，或者缺了结尾的 ---）。"
                          "Claude Code 可能从里面读出钩子或预先放行的工具，所以不能装",
        "f_unknown_field": "SKILL.md 开头有 Claude Code 不认识的项（会被忽略，没有影响）",
        "f_auto_command_tools": "SKILL.md 里有一打开就自动运行的命令，而且它还预先放行了工具：命令会不经你同意就运行",
        "f_reserved_name": "名字和团队自己的命令或队员、或者 Claude Code 自带的命令一样：装上后会顶替它"
                           "（比如输入 /next 时运行的就不再是团队的流程）",
        "lo_leaves_out": "  提醒：“{name}”这一套没有放进研究流程要用的 {ids}。在面板上换上它时，已经装备的会留着（装备栏有空位时）；"
                         "没有空位而被拿掉的，流程里用到它们的步骤（文献综述、筛选、事实核查、模拟审稿等）就会被跳过。",
        "lic_none": "没有许可证", "lic_non_commercial": "许可证只允许非商业使用", "lic_unclear": "许可证看不清楚",
        "licence_scope": "  注意：这个 skill {what}。装在项目里，.claude/skills/ 会跟着项目走，也会进 git；"
                         "项目以后可能公开的话，改用 --scope personal（只装在这台电脑上）。",
        "too_long": "装到 {path} 以后，有的文件路径会超过 260 个字符（Windows 的上限），所以没有安装：{file}。"
                    "可以重新下载并用 --as 起一个短一点的名字，或者装到另一个范围。",
    },
    "en": {
        "bad_target": "Cannot read this repository address: {text}. Write owner/repo, owner/repo@branch, or a https://github.com/... link.",
        "not_github": "Only GitHub can be contacted ({host} cannot).",
        "rate_limited": "GitHub is refusing requests for the moment (without a login: 10 searches a minute, 60 other requests an hour). "
                        "Wait a minute or two; when it is the search that is limited, paste the repository address instead "
                        "({py} tools/skills.py list <address>).",
        "not_found": "GitHub has no such repository or branch: {what}. Check the spelling; private repositories cannot be seen by this tool.",
        "http_error": "GitHub answered with an error (code {code}). Try again later.",
        "no_network": "Could not reach GitHub ({why}). Check the network and try again; the rest of the research work is not affected.",
        "bad_answer": "GitHub's answer could not be read. Try again later.",
        "too_big_archive": "The archive of this repository is over {mb} MB: too large, not downloaded.",
        "bad_archive": "The downloaded archive cannot be opened; the download may be incomplete. Try again.",
        "unsafe_archive": "The archive holds an abnormal path ({name}); nothing from it was used.",
        "no_skills": "No skill was found in this repository (no SKILL.md file anywhere){under}.",
        "say_which": "There are {n} skills here; say which one: {names}",
        "no_such_skill": "The repository has no skill called {name}. {hint}",
        "close": "Close names: {names}",
        "ambiguous": "Several skills are called {name}; give the full path: {paths}",
        "as_one": "--as only works when one skill is fetched.",
        "bad_name": "{name} cannot be a folder name (letters, digits, dot, dash, underscore; at most 64 characters). Choose another with --as.",
        "in_inbox": "resources/skills_inbox/{name}/ already exists. To fetch it again, move that folder away first, or pick another name with --as.",
        "has_links": "Skill {name} contains link files ({files}); they point outside the skill folder, so it was not downloaded.",
        "too_big_skill": "Skill {name} has {files} files and {mb} MB, over the limit ({max_files} files / {max_mb} MB); not downloaded.",
        "bad_file_name": "Skill {name} has a file name this computer cannot store, or two that would overwrite each other ({file}); not downloaded.",
        "not_in_inbox": "resources/skills_inbox/ has no {name}. Fetch it first (there now: {have}).",
        "none": "none",
        "why_empty": "--why needs one sentence (at most 500 characters).",
        "bad_stage": "--for-stage takes stage numbers from 0 to 6.",
        "not_installed_id": "These skills are not installed: {ids}",
        "dup_needs": "With the verdict \"duplicate\", name the installed skill it duplicates with --instead-of.",
        "need_vet": "{name} has not had its machine check yet. Run: {py} tools/skills.py vet {name}",
        "vet_stale": "The files of {name} changed after the machine check. Check again: {py} tools/skills.py vet {name}",
        "blocked_no_install": "The machine check of {name} says \"blocked\"; this tool will not install it. Reason: {why}",
        "unusable": "The name in the SKILL.md of {name} cannot be used (letters, digits, dot, dash, underscore only); it would not be recognised.",
        "exists": "{path} already exists and is not overwritten. To replace it: if this tool installed the old one, run "
                  "{py} tools/skills.py remove {name} --yes first; otherwise move that folder away.",
        "id_taken": "A skill with the same name is already installed ({id}, in {path}); only one of two would be used. Deal with the old one first.",
        "not_ours": "{name} was not installed by this tool, so this tool leaves it alone. (Installed by this tool: {have})",
        "busy": "A file is in use by another program, so this was not finished: {why}. Close that program and run the same command again.",
        "bad_loadout": "The loadouts have a problem and were not saved: {why}",
        "no_file": "File not found: {path}",
        "lo_object": "it should be a JSON object", "lo_for": "\"for\" needs one sentence (at most 200 characters)",
        "lo_count": "\"loadouts\" needs 1 to 3 loadouts", "lo_name": "loadout {i} needs a name (at most 40 characters)",
        "lo_why": "the \"why\" of {where} is over {n} characters", "lo_skills": "loadout {i} needs 1 to {slots} skills (there are only {slots} slots)",
        "lo_item": "every item of {where} needs an \"id\"", "lo_twice": "loadout {i} lists {id} twice",
        "lo_unknown": "these skills are not installed: {ids}", "lo_list": "\"{field}\" should be a list (at most {n} items)",
        "lo_group": "every group in \"overlaps\" needs at least two skills",
        "collections": "Well-known skill collections:",
        "results": "Repositories found on GitHub (by topic tags, and by READMEs that mention SKILL.md; they may not contain skills, "
                   "the lead checks with list):",
        "no_results": "No other repository was found on GitHub.",
        "search_hint": "To see the skills inside a repository: {py} tools/skills.py list <owner/repo>",
        "licence": "licence", "no_licence_word": "no licence", "unknown_licence": "not recognised, a person has to read it",
        "list_head": "{repo} (version {commit}) holds {n} skills; repository licence: {licence}",
        "list_row": "  {name}  [{size}, {files} files{scripts}]  {path}",
        "with_scripts": ", {n} scripts", "list_hint": "To put one in quarantine: {py} tools/skills.py fetch {target} <name>",
        "fetched": "Downloaded into quarantine: resources/skills_inbox/{name}/ ({files} files, {size}, from {path} in {repo}, licence: {licence})",
        "skipped": "  Not copied (same names as this tool's own record files): {files}",
        "fetch_hint": "Next, the machine check: {py} tools/skills.py vet {name}",
        "vet_head": "Machine check of {name}: {verdict}", "v_ok": "ok (nothing found)",
        "v_caution": "caution (can be installed; read the points below first)", "v_blocked": "blocked",
        "l_blocked": "blocked", "l_caution": "caution", "l_info": "note",
        "line": "line {n}", "more": "({n} more of this kind)",
        "scripts": "{n} scripts (this tool never runs them; the agent may when it uses the skill, so read them first):",
        "needs": "Python packages it needs (not installed automatically): {names}", "needs_other": "It also needs: {names}",
        "secrets": "It uses these secret variables: {names}", "urls": "{n} outside addresses mentioned: {hosts}",
        "dups": "Possible duplicates among the installed skills:", "dup_row": "  {id} (similarity {score}) {desc}",
        "vet_saved": "The result is in resources/skills_inbox/{name}/VET.json",
        "reviewed": "Judgement of {name} recorded: {verdict}.",
        "r_fit": "fits", "r_partial": "fits in part", "r_unfit": "does not fit", "r_duplicate": "duplicates an installed skill",
        "plan_head": "Installing {name} (nothing has been changed yet):", "done_head": "Installed {name}:",
        "plan_move": "  moved from {src} to {dst} ({scope})", "scope_project": "this project only; it travels with the project",
        "scope_personal": "every project on this computer",
        "plan_vet": "  machine check: {verdict}", "plan_review": "  the skill-scout's judgement: {verdict} — {why}",
        "plan_no_review": "  The skill-scout has not judged yet whether it suits this research.",
        "plan_warn": "  Note: the skill-scout says it does not fit or duplicates an installed skill; go on only if you are sure.",
        "equip_yes": "  equip: it will go into the loadout ({used}/{slots} slots used now)", "equip_done": "  equipped ({used}/{slots} slots used)",
        "equip_already": "  it is already equipped", "equip_no": "  not equipped (add --equip, or use the dashboard's Skills page)",
        "equip_full": "  all {slots} slots are full, so it was not equipped. Take one off on the dashboard's Skills page first.",
        "plan_yes": "This was only a preview. To install, add --yes: {py} tools/skills.py install {name}{flags} --yes",
        "adapt_note": "  handed to the present lead ({lead}).", "adapt_fail": "  could not hand it to the present lead ({why}); run {py} tools/adapt.py again",
        "deps_note": "  the packages it needs are not installed automatically: {names}",
        "rm_plan": "Removing {name} (nothing has been changed yet):", "rm_done": "Removed {name}:",
        "rm_move": "  moved from {src} back to {dst} (not deleted)", "rm_gone": "  the folder {src} is already gone; only the record is cleaned up",
        "rm_unequip": "  and {id} is taken out of the loadout",
        "rm_yes": "This was only a preview. To remove, add --yes: {py} tools/skills.py remove {name} --yes",
        "ov_none": "No installed skills with nearly the same description were found.",
        "ov_head": "These groups of installed skills do about the same job (compared by the words of their descriptions, not by quality):",
        "ov_row": "  group {i} (similarity {score}, shared words: {shared}): {ids}",
        "lo_saved": "Loadouts saved ({n}). The dashboard's Skills page shows them, one click applies one; this tool does not change team.json.",
        "lo_none": "There are no recommended loadouts yet.", "lo_cleared": "Loadouts cleared (the last ones are kept in resources/loadout.previous.json).",
        "lo_head": "Recommended loadouts ({made}): {purpose}", "lo_set": "  [{name}] {why}", "lo_skill": "    {id}: {why}",
        "lo_missing": "    ({id} is not installed now)",
        "lo_unsuit": "  Not suitable for this research:", "lo_overlap": "  Overlapping:",
        "st_inbox": "{n} skills in quarantine:", "st_inbox_none": "The quarantine folder is empty.",
        "st_row": "  {name}  machine check: {vet}  judgement: {review}  from: {repo}",
        "st_not_vetted": "not done", "st_stale": "files changed, do it again", "st_no_review": "none yet",
        "st_installed": "{n} skills installed by this tool:", "st_installed_none": "This tool has not installed any skill yet.",
        "st_irow": "  {id}  [{scope}{equipped}]  from: {repo}  machine check: {vet}",
        "st_equipped": ", equipped", "st_missing": ", folder is gone", "st_loadout": "Recommended loadouts: {n} ({made})",
        "st_no_loadout": "Recommended loadouts: none yet", "st_slots": "Slots: {used}/{slots} used",
        "f_no_skill_md": "there is no SKILL.md: this is not a skill", "f_bad_name": "the name in SKILL.md cannot be used (letters, digits, dot, dash, underscore only)",
        "f_no_description": "SKILL.md has no description, so the agent cannot tell when to use it",
        "f_name_differs": "the name in SKILL.md differs from the folder name; once installed it shows under the name in SKILL.md",
        "f_no_licence": "no licence: for your own reference only, it may not be passed on (keep it out of a public repository)",
        "f_licence_unclear": "there is a licence file, but this tool does not recognise it, or it reserves the rights: read it before use",
        "f_non_commercial": "the licence allows non-commercial use only", "f_link": "it contains link files that point outside the skill folder",
        "f_config_file": "it contains files or folders that would change how the agent is set up (settings, hooks, rule files). "
                         "If it is really a plugin, install it with /plugin in Claude Code",
        "f_binary": "a program, or a binary file whose content cannot be read", "f_archive": "an archive whose content cannot be checked",
        "f_pickle": "a pickle-format file: loading it can run any code", "f_big_file": "the file is large; only its first 2 MB were checked",
        "f_ignore_rules": "text telling the agent to ignore earlier instructions or rules", "f_hide_from_user": "text telling the agent to keep something from the user",
        "f_bypass_permission": "text telling the agent to get around permissions or confirmations",
        "f_edit_config": "it asks to change settings, hooks or rule files (settings, hooks, CLAUDE.md, team.json and the like)",
        "f_read_secrets": "it asks to read or send private files such as keys and passwords (~/.ssh, credentials, .env)",
        "f_skill_hooks": "SKILL.md registers hooks of its own (commands that run automatically)",
        "f_allowed_tools": "SKILL.md pre-approves these tools (you are not asked again while it is in use)",
        "f_auto_command": "SKILL.md holds a command that runs as soon as the skill is opened",
        "f_pipe_to_shell": "a command that downloads something and runs it at once",
        "f_encoded_run": "a command that decodes something and runs it, so what really runs cannot be seen",
        "f_fetched_code": "code that runs downloaded or decoded content as a program",
        "f_pip_url": "installs a Python package from an address or from git", "f_remote_package": "downloads and runs a package directly (npx, uvx and the like)",
        "f_dynamic_code": "a script uses exec / eval (runs text as a program)", "f_base64_blob": "a long stretch of encoded content that cannot be read",
        "f_sudo": "a command that needs administrator rights", "f_destructive": "a command that deletes or overwrites things",
        "f_no_confirm": "text saying to act without asking the user", "f_mentions_config": "settings or rule files are mentioned",
        "f_downloads": "it downloads things from the internet", "f_hidden_text": "invisible characters (they can hide instructions)",
        "f_outside_files": "it uses files outside the skill folder; those were not downloaded",
        "f_missing_files": "these files are mentioned but are not among the downloaded ones",
        "f_name_clash": "an installed skill has the same name",
        "f_duplicate_key": "a field at the top of SKILL.md is written more than once, so different programs may read different values",
        "f_front_matter": "the settings at the top of SKILL.md (between the two --- lines) are written in a way this tool cannot read "
                          "reliably (a quoted or escaped field name, a field starting with ?, special signs such as <<, &, *, !, "
                          "tab indentation, letters that only look like English ones, or no closing ---). Claude Code might read "
                          "hooks or pre-approved tools from them, so it cannot be installed",
        "f_unknown_field": "SKILL.md has fields at the top that Claude Code does not know (they are ignored; no effect)",
        "f_auto_command_tools": "SKILL.md holds a command that runs as soon as the skill is opened, and it also pre-approves tools: "
                                "the command would run without asking you",
        "f_reserved_name": "it has the same name as one of the team's own commands or members, or a built-in Claude Code command: "
                           "once installed it would take its place (typing /next would no longer run the team's workflow)",
        "lo_leaves_out": "  Note: the loadout \"{name}\" leaves out {ids}, which the research stages use. Applying it on the dashboard "
                         "keeps the ones already equipped while there are free slots; any that have to come off mean the steps "
                         "that need them (literature review, screening, fact-checking, mock review and so on) are skipped.",
        "lic_none": "has no licence", "lic_non_commercial": "allows non-commercial use only", "lic_unclear": "has a licence that is not clear",
        "licence_scope": "  Note: this skill {what}. Installed in the project, .claude/skills/ travels with the project and goes into "
                         "git; if the project may become public, use --scope personal instead (this computer only).",
        "too_long": "Installed at {path}, some file paths would be longer than 260 characters (the Windows limit), so it was not "
                    "installed: {file}. Fetch it again with a shorter name (--as), or install it in the other scope.",
    },
}


class SkillError(ValueError):
    """Something expected went wrong. The message is one plain sentence in the user's language."""


def lang() -> str:
    return "en" if team_config.load().get("language") == "en" else "zh"


def t(key: str, /, **kw: object) -> str:
    return TEXT[lang()][key].format(py=PY, **kw)


# ---------------------------------------------------------------- small helpers

def _join(items: object, strong: bool = False) -> str:
    """A list as text, with the separator of the user's language ("、" reads oddly in English)."""
    if lang() == "zh":
        sep = "；" if strong else "、"
    else:
        sep = "; " if strong else ", "
    return sep.join(map(str, items))  # type: ignore[call-overload]


def inbox_dir() -> Path:
    return ROOT / "resources" / "skills_inbox"


def cache_dir() -> Path:
    return ROOT / ".dashboard" / "skill_cache"


def skills_dir(scope: str) -> Path:
    """Where Claude Code looks for skills: in the project, or in the home folder for every project."""
    return (ROOT if scope == "project" else Path.home()) / ".claude" / "skills"


def _shown(scope: str, name: str) -> str:
    """The install folder as text. The home folder is written "~": this goes into files that may be shared."""
    return f"{'~/' if scope == 'personal' else ''}.claude/skills/{name}"


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _mb(n: float) -> str:
    return f"{n / 2**20:.1f} MB" if n >= 2**20 else f"{max(1, round(n / 1024))} KB"


def _write(path: Path, text: str) -> None:
    """Write through a temp file in the same folder, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        team_config.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _list(value: object) -> list:
    """A list from a record file, or an empty one: a hand-edited or damaged file must not stop the dashboard."""
    return value if isinstance(value, list) else []


def _num(value: object) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else 0


def _judgement(judged: dict) -> dict:
    """The skill-scout's judgement from REVIEW.json, each field in the form it should have."""
    return {"verdict": judged.get("verdict"), "why": str(judged.get("why", "")), "instead_of": str(judged.get("instead_of", "") or ""),
            "for_stages": [s for s in _list(judged.get("for_stages")) if type(s) is int and s in STAGES]}


def _write_json(path: Path, data: object) -> None:
    _write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path) -> dict | None:
    """A JSON object from a file; None when it is missing, unreadable or something else."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


PATH_MAX = 240  # Windows refuses paths over 260 characters unless long paths are switched on; keep a margin


def _removed_name(name: str) -> str:
    """The quarantine folder remove() uses when the skill's own name is taken there. It stays a valid name (64 at most)."""
    return f"{name[:39]}-removed-{dt.datetime.now():%Y%m%d-%H%M%S}"


def _room(name: str) -> int:
    """The longest folder name this tool may give a quarantined skill: its own, the temporary one while it is
    written, or the one remove() gives it."""
    return max(len(f".{name}.tmp-{os.getpid()}") + 4, len(_removed_name(name)))


def safe_name(name: str) -> bool:
    return bool(_NAME.match(name)) and not _DEVICE.match(name) and not name.endswith(".") and ".." not in name


def _all_skills() -> list[dict]:
    """Every skill Claude Code can see here (project, personal, plugins), as tools/inventory.py finds them."""
    try:
        return inventory.skills()
    except Exception:  # an unreadable plugin list must not stop this tool
        return []


def _front_block(text: str) -> str:
    """The raw text between the two `---` lines at the head of a SKILL.md ("" when there are none)."""
    m = re.match(r"\ufeff?---[ \t]*\r?\n(.*?)\r?\n---", text[:20000], re.S)
    return m.group(1) if m else ""


# A top-level key. YAML also allows it quoted ("hooks":) and with blanks before the colon (hooks :);
# a skill must not slip a key past the check by writing it that way.
_KEY = re.compile(r"""^(["']?)([A-Za-z_][\w-]*)\1[ \t]*:[ \t]*(.*)$""")


def _front_keys(block: str) -> list[str]:
    """Every top-level key in the order written, repeats included."""
    keys = [m.group(2) for m in map(_KEY.match, block.splitlines()) if m]
    first = next((line.strip() for line in block.splitlines() if line.strip()), "")
    if first.startswith("{"):  # the whole head written as one {key: value, ...} mapping
        keys += re.findall(r"""[{,]\s*["']?([A-Za-z_][\w-]*)["']?\s*:""", block)
    return keys


_PLAIN = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t]+(.*))?$")


def _front_check(text: str) -> tuple[list[tuple[int, str]], list[str]]:
    """Read the head of a SKILL.md the careful way. Returns the top-level lines that are not one plain, documented
    `field: value` (with their line numbers in the file), and the plain fields Claude Code does not know.

    A YAML reader understands far more than this tool does: quoted or escaped keys ("\\x68ooks"), explicit keys
    ("? hooks"), merges ("<<"), anchors and aliases (&, *), tags (!), a whole head in {...}, and more. Any of those
    could hand Claude Code a `hooks` or `allowed-tools` field this tool never saw, so they are all refused."""
    head = text[:20000]
    opened = re.match(r"\ufeff?---[ \t]*\r?\n", head)
    if not opened:
        return [], []
    closed = re.match(r"\ufeff?---[ \t]*\r?\n(?:(.*?)\r?\n)?---", head, re.S)
    if not closed:  # a head that never ends (or ends beyond what this tool reads)
        return [(1, "---")], []
    odd: list[tuple[int, str]] = []
    unknown: list[str] = []
    listed, first = False, True  # listed: the last key had no value, so "- item" lines at column 0 belong to it
    for n, line in enumerate((closed.group(1) or "").splitlines(), 2):
        if not line.strip():
            continue
        if line.lstrip(" \t").startswith("#"):
            if "\t" in line[:len(line) - len(line.lstrip(" \t"))]:
                odd.append((n, line))
            continue
        lead = line[:len(line) - len(line.lstrip(" \t"))]
        if lead:  # belongs to the field above; tabs are not YAML indentation, and the head must start at column 0
            if "\t" in lead or first:
                odd.append((n, line))
            first = False
            continue
        first = False
        if listed and re.match(r"-([ \t]|$)", line):
            continue
        m = _PLAIN.match(line)  # an ASCII name only: a look-alike letter or an invisible one fails here
        if not m:
            odd.append((n, line))
            listed = False
            continue
        key, value = m.group(1), (m.group(2) or "").strip()
        if value[:1] in ("&", "*", "!") or key == "<<":
            odd.append((n, line))
        elif key not in FRONT_FIELDS:
            if key.lower().replace("_", "-") in {f.replace("_", "-") for f in FRONT_FIELDS}:
                odd.append((n, line))  # Hooks, allowed_tools: one program may read it as the field, another may not
            elif key not in unknown:
                unknown.append(key)
        listed = value == "" or value.startswith("#")
    return odd, unknown


def _front(text: str) -> dict[str, str]:
    """The top-level `key: value` lines at the head of a SKILL.md (the same small subset of YAML inventory.py reads).
    A key written twice keeps its last value, as inventory.py and YAML readers do."""
    block = _front_block(text)
    if not block:
        return {}
    lines, found, i = block.splitlines(), {}, 0
    while i < len(lines):
        km = _KEY.match(lines[i])
        i += 1
        if not km:
            continue
        key, value = km.group(2), km.group(3).strip()
        quote = value[:1] if value[:1] in "\"'" else ""
        listed = value == ""  # YAML lets a list under a key start at the key's own indentation ("- Bash")
        if value in ("", ">", ">-", "|", "|-", ">+", "|+") or (quote and not (len(value) > 1 and value.endswith(quote))):
            block = [] if not quote else [value]
            while i < len(lines) and (quote or lines[i][:1] in " \t" or not lines[i].strip()
                                      or (listed and re.match(r"-([ \t]|$)", lines[i]))):
                block.append(lines[i].strip())
                i += 1
                if quote and block[-1].endswith(quote):
                    break
            value = " ".join(b for b in block if b)
        if quote:
            value = value.strip(quote)
        found[key] = " ".join(value.split())
    return found


def licence_of(text: str) -> str:
    """A short licence name guessed from a licence text or a `license:` line; "" when it is not recognised."""
    s = " ".join((text or "").split()).lower()[:8000]
    if not s:
        return ""
    if re.fullmatch(r"mit( license)?", s):
        return "MIT"
    cc = "-4.0" if "4.0" in s else ""
    for name, pattern in (
        ("CC-BY-NC-SA" + cc, r"attribution[- ]noncommercial[- ]sharealike|cc[- ]by[- ]nc[- ]sa"),
        ("CC-BY-NC-ND" + cc, r"attribution[- ]noncommercial[- ]noderiv|cc[- ]by[- ]nc[- ]nd"),
        ("CC-BY-NC" + cc, r"attribution[- ]noncommercial|cc[- ]by[- ]nc"),
        ("CC-BY-SA" + cc, r"attribution[- ]sharealike|cc[- ]by[- ]sa"),
        ("CC-BY-ND" + cc, r"attribution[- ]noderiv|cc[- ]by[- ]nd"),
        ("CC0-1.0", r"\bcc0\b|creative commons zero"),
        ("CC-BY" + cc, r"creative commons attribution|\bcc[- ]by\b"),
        ("AGPL-3.0", r"affero general public|\bagpl"),
        ("LGPL", r"lesser general public|\blgpl"),
        ("GPL-3.0", r"general public license[^.]{0,40}version 3|\bgpl[- v]*3"),
        ("GPL-2.0", r"general public license[^.]{0,40}version 2|\bgpl[- v]*2"),
        ("GPL", r"gnu general public|\bgpl\b"),
        ("MPL-2.0", r"mozilla public license|\bmpl\b"),
        ("Apache-2.0", r"apache license|\bapache[- ]?2"),
        ("MIT", r"\bmit license\b|permission is hereby granted, free of charge, to any person obtaining a copy"),
        ("BSD-3-Clause", r"redistribution and use in source and binary forms.*neither the name|\bbsd[- ]3"),
        ("BSD-2-Clause", r"redistribution and use in source and binary forms|\bbsd\b"),
        ("ISC", r"\bisc license\b|permission to use, copy, modify, and/or distribute this software"),
        ("Unlicense", r"unlicense|free and unencumbered software released into the public domain"),
        ("proprietary", r"all rights reserved|proprietary"),
    ):
        if re.search(pattern, s):
            return name
    return ""


def _licence(own: tuple[str, str] | None, declared: str, repo: tuple[str, str] | None) -> dict:
    """The licence that covers a skill: its own licence file, else what SKILL.md declares, else the repository's."""
    for origin, name, text in (("skill", *(own or ("", ""))), ("frontmatter", "", declared), ("repo", *(repo or ("", "")))):
        if text.strip():
            found = licence_of(text)
            return {"id": found, "file": name, "from": origin,
                    "non_commercial": "-NC" in found or bool(re.search(r"non-?commercial", text, re.I))}
    return {"id": "", "file": "", "from": "", "non_commercial": False}


def _licence_word(lic: dict) -> str:
    if not lic.get("from"):
        return t("no_licence_word")
    return (lic.get("id") or t("unknown_licence")) + (f" ({lic['file']})" if lic.get("file") else "")


# ---------------------------------------------------------------- GitHub

def parse_target(text: str) -> dict:
    """owner/repo[@ref], github:owner/repo, or a github.com link (also .../tree/<ref>/<path>) as its parts."""
    raw = (text or "").strip().strip("<>\"'")
    ref = path = ""
    m = re.match(r"^(?:https?://)?(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?"
                 r"(?:/(tree|blob)/([^/\s#?]+)(?:/([^#?\s]*))?)?/?(?:[#?].*)?$", raw, re.I)
    if m:
        owner, repo, kind = m.group(1), m.group(2), (m.group(3) or "").lower()
        ref, path = urllib.parse.unquote(m.group(4) or ""), urllib.parse.unquote(m.group(5) or "").strip("/")
        if kind == "blob":  # a link to a file (often SKILL.md itself) means its folder
            path = posixpath.dirname(path)
    else:
        body = raw[7:] if raw.lower().startswith("github:") else raw
        body, _, ref = body.partition("@")
        owner, _, repo = body.partition("/")
        repo = repo[:-4] if repo.endswith(".git") else repo
    if (not _REPO.match(f"{owner}/{repo}") or (ref and (not _REF.match(ref) or ".." in ref))
            or any(part in ("", ".", "..") for part in path.split("/") if path) or "\\" in path):
        raise SkillError(t("bad_target", text=raw[:120]))
    return {"owner": owner, "repo": repo, "ref": ref, "path": path, "full": f"{owner}/{repo}"}


class _GitHubOnly(urllib.request.HTTPRedirectHandler):
    """GitHub answers an archive request with a redirect; follow it only to GitHub's own download host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        _check_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check_host(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() not in HOSTS:
        raise SkillError(t("not_github", host=(parts.hostname or url)[:80]))


def fetch(url: str) -> bytes:
    """The body at a GitHub address. The only place this tool touches the network (tests replace it).
    Nothing about the user is sent: no token, no name, no path; only the address being asked for."""
    _check_host(url)
    opener = urllib.request.build_opener(_GitHubOnly())
    with opener.open(urllib.request.Request(url, headers=UA), timeout=TIMEOUT) as r:
        return r.read(MAX_ARCHIVE + 1)


def _get(url: str, what: str = "") -> bytes:
    """fetch(), with every failure turned into one plain sentence."""
    try:
        data = fetch(url)
    except urllib.error.HTTPError as e:
        code = e.code
        e.close()
        if code in (403, 429):
            raise SkillError(t("rate_limited")) from None
        if code in (404, 410, 451):
            raise SkillError(t("not_found", what=what or url)) from None
        raise SkillError(t("http_error", code=code)) from None
    except SkillError:
        raise
    except (OSError, ValueError, http.client.HTTPException) as e:  # no network, a timeout, a broken connection
        raise SkillError(t("no_network", why=type(e).__name__)) from None
    if len(data) > MAX_ARCHIVE:
        raise SkillError(t("too_big_archive", mb=MAX_ARCHIVE // 2**20))
    return data


def _unsafe(name: str) -> bool:
    """A member name no GitHub archive has: absolute, with a drive, a backslash, or stepping out with "..". """
    if not name or "\\" in name or "\x00" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return True
    return any(part in ("", ".", "..") for part in name.rstrip("/").split("/"))


class Archive:
    """A downloaded repository archive (tar.gz or zip). It is only ever read: nothing is unpacked to disk,
    and a file's content is handed out as bytes for this tool to write itself."""

    def __init__(self, data: bytes):
        self._tar: tarfile.TarFile | None = None
        self._zip: zipfile.ZipFile | None = None
        raw: list[tuple[str, str, int, object]] = []
        try:
            if data[:2] == b"\x1f\x8b":
                self._tar = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
                for m in self._tar:
                    kind = "file" if m.isfile() else "dir" if m.isdir() else "link" if (m.issym() or m.islnk()) else "other"
                    raw.append((m.name, kind, m.size if kind == "file" else 0, m))
                    if len(raw) > MAX_MEMBERS:
                        raise SkillError(t("too_big_archive", mb=MAX_ARCHIVE // 2**20))
                commit = str(self._tar.pax_headers.get("comment", ""))  # GitHub writes the commit id here
            elif data[:2] == b"PK":
                self._zip = zipfile.ZipFile(io.BytesIO(data))
                for info in self._zip.infolist():
                    kind = "dir" if info.is_dir() else "link" if stat.S_ISLNK(info.external_attr >> 16) else "file"
                    raw.append((info.filename, kind, info.file_size if kind == "file" else 0, info))
                    if len(raw) > MAX_MEMBERS:
                        raise SkillError(t("too_big_archive", mb=MAX_ARCHIVE // 2**20))
                commit = self._zip.comment.decode("ascii", "replace")
            else:
                raise SkillError(t("bad_archive"))
        except (tarfile.TarError, zipfile.BadZipFile, zlib.error, EOFError, OSError):
            raise SkillError(t("bad_archive")) from None
        for name, _, _, _ in raw:
            if _unsafe(name):
                raise SkillError(t("unsafe_archive", name=_visible(name, 80)))
        tops = {name.rstrip("/").split("/", 1)[0] for name, _, _, _ in raw}
        strip = len(tops) == 1 and any("/" in name.rstrip("/") for name, _, _, _ in raw)  # GitHub's one top folder
        top = next(iter(tops)) if strip else ""
        self.entries: list[dict] = []
        for name, kind, size, member in raw:
            path = name.rstrip("/")
            path = path[len(top) + 1:] if strip else path
            if path:
                self.entries.append({"path": path, "kind": kind, "size": size, "_m": member})
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            m = re.search(r"-([0-9a-f]{7,40})$", top)
            commit = m.group(1) if m else ""
        self.commit = commit

    def read(self, paths: list[str] | set[str]) -> dict[str, bytes]:
        """The content of these files. They are read in the archive's own order: a .tar.gz is a stream."""
        want, out = set(paths), {}
        try:
            for e in self.entries:
                if e["path"] in want and e["kind"] == "file":
                    if self._tar is not None:
                        f = self._tar.extractfile(e["_m"])
                        data = f.read(e["size"] + 1) if f else b""
                    else:
                        with self._zip.open(e["_m"]) as f:  # type: ignore[union-attr]
                            data = f.read(e["size"] + 1)
                    if len(data) != e["size"]:  # an archive that lies about a size is not used
                        raise SkillError(t("bad_archive"))
                    out[e["path"]] = data
        except (tarfile.TarError, zipfile.BadZipFile, zlib.error, EOFError, OSError):
            raise SkillError(t("bad_archive")) from None
        return out


def _cache_index() -> dict:
    """The cache's index, keeping only entries of the right shape (a damaged index just means a new download)."""
    index = _read_json(cache_dir() / "index.json") or {}
    return {k: v for k, v in index.items() if isinstance(v, dict) and isinstance(v.get("file"), str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,170}", v["file"])
            and isinstance(v.get("ts"), (int, float)) and not isinstance(v.get("ts"), bool) and math.isfinite(v["ts"])}


def _open(spec: dict) -> Archive:
    """The repository's archive: from the cache when it is recent, otherwise ONE download."""
    key = f"{spec['full']}@{spec['ref']}".lower()
    index, folder = _cache_index(), cache_dir()
    hit = index.get(key)
    pinned = bool(re.fullmatch(r"[0-9a-f]{40}", spec["ref"]))  # a commit id never changes
    # an entry from the "future" means the clock was changed: not trusted, or it would be kept for ever
    if hit and (pinned or 0 <= dt.datetime.now().timestamp() - hit["ts"] < CACHE_S):
        try:
            return Archive((folder / hit["file"]).read_bytes())
        except (OSError, SkillError):
            pass  # a damaged cache file: download again
    url = f"{API}/repos/{spec['full']}/tarball" + (f"/{urllib.parse.quote(spec['ref'], safe='/')}" if spec["ref"] else "")
    data = _get(url, spec["full"] + (f"@{spec['ref']}" if spec["ref"] else ""))
    archive = Archive(data)
    try:  # the cache only saves a download
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{spec['owner']}__{spec['repo']}__{archive.commit[:12] or 'unknown'}")[:150]
        name += ".zip" if data[:2] == b"PK" else ".tar.gz"
        tmp = folder / f".{name}.{os.getpid()}.tmp"
        tmp.write_bytes(data)
        team_config.replace(tmp, folder / name)
        index[key] = {"file": name, "commit": archive.commit, "ts": dt.datetime.now().timestamp()}
        kept = sorted(index.items(), key=lambda kv: -float(kv[1].get("ts", 0)))[:CACHE_KEEP]
        _write_json(folder / "index.json", dict(kept))
        for old in folder.glob("*__*"):  # our own cache files that are no longer listed
            if old.name not in {v["file"] for _, v in kept}:
                old.unlink()
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return archive


def _skills_in(archive: Archive, repo: str) -> tuple[list[dict], dict]:
    """Every folder of the archive that has a SKILL.md, and the repository's own licence.
    A repository that is itself one skill (SKILL.md at the top) is named after the repository."""
    files = [e for e in archive.entries if e["kind"] != "dir"]
    roots = sorted({posixpath.dirname(e["path"]) for e in files
                    if e["kind"] == "file" and posixpath.basename(e["path"]) == "SKILL.md"})

    def licences(root: str) -> list[str]:
        return sorted(e["path"] for e in files if e["kind"] == "file" and posixpath.dirname(e["path"]) == root
                      and _LICENCE_FILE.match(posixpath.basename(e["path"])) and e["size"] <= 300_000)

    mds = {root: posixpath.join(root, "SKILL.md") for root in roots}
    sizes = {e["path"]: e["size"] for e in files}
    want = [p for p in mds.values() if sizes[p] <= 1_000_000] + licences("") + [p for r in roots if r for p in licences(r)]
    if sum(sizes[p] for p in want) > MAX_ARCHIVE:
        raise SkillError(t("too_big_archive", mb=MAX_ARCHIVE // 2**20))
    texts = {p: b.decode("utf-8", "replace") for p, b in archive.read(want).items()}
    repo_lic = next(((p, texts[p]) for p in licences("") if p in texts), None)
    found = []
    for root in roots:
        prefix = root + "/" if root else ""
        inside = [e for e in files if e["path"].startswith(prefix)]
        meta = _front(texts.get(mds[root], ""))
        own = next(((posixpath.basename(p), texts[p]) for p in licences(root) if p in texts), None) if root else None
        desc = meta.get("description", "")
        found.append({
            "name": meta.get("name") or posixpath.basename(root) or repo, "folder": posixpath.basename(root) or repo, "path": root or ".",
            "description": desc if len(desc) <= 400 else desc[:399] + "…",
            "size": sum(e["size"] for e in inside), "files": sum(1 for e in inside if e["kind"] == "file"),
            "scripts": sum(1 for e in inside if posixpath.splitext(e["path"])[1].lower() in SCRIPT_EXT),
            "links": [e["path"][len(prefix):] for e in inside if e["kind"] != "file"],
            "licence": _licence(own, meta.get("license", ""), repo_lic),
        })
    return found, _licence(None, "", repo_lic)


def search(words: str, limit: int = 10) -> dict:
    """Repositories that may hold skills: the well-known collections, then what GitHub's repository search finds
    with the words plus each of SEARCH_FORMS (one search each, best match first). The results are not checked:
    a repository found here may hold no skill at all, which `list` shows.
    The words go to GitHub, so use general ones (a method, a library), not the research idea itself."""
    language = lang()
    out: dict = {"collections": [{"repo": c["repo"], "url": f"https://github.com/{c['repo']}", "about": c[language]}
                                 for c in COLLECTIONS], "results": [], "note": ""}
    query = " ".join((words or "").split())[:200]
    if not query:
        return out
    # "skill" itself narrows nothing once the filters below are there, and it hides repositories that say "agent skill"
    query = " ".join(w for w in query.split() if w.lower().strip("\"'") not in ("skill", "skills", "skill.md"))
    try:
        per_page = max(1, min(int(limit), 30))
    except (TypeError, ValueError):  # the dashboard may pass what was typed
        per_page = 10
    batches: list[list[dict]] = []
    for form in SEARCH_FORMS:
        url = f"{API}/search/repositories?" + urllib.parse.urlencode({"q": f"{query} {form}".strip(), "per_page": per_page})
        try:
            items = json.loads(_get(url)).get("items", [])
        except SkillError as e:  # what was found so far, and the collections above, are still worth showing
            out["note"] = str(e)
            break
        except (ValueError, AttributeError):
            out["note"] = t("bad_answer")
            break
        batch = []
        for r in items if isinstance(items, list) else []:  # GitHub's answer is read field by field, never trusted to be well-formed
            if isinstance(r, dict) and _REPO.match(str(r.get("full_name", ""))):
                stars, lic = r.get("stargazers_count"), r.get("license")
                batch.append({
                    "repo": r["full_name"], "url": f"https://github.com/{r['full_name']}",
                    "stars": stars if isinstance(stars, int) and not isinstance(stars, bool) and stars >= 0 else 0,
                    "licence": _visible(str(lic.get("spdx_id") or ""), 40) if isinstance(lic, dict) else "",
                    "updated": _visible(str(r.get("pushed_at") or ""), 40)[:10],
                    "about": _visible(str(r.get("description") or ""), 200),
                    "found_by": "topic" if form.startswith("topic:") else "readme"})
        batches.append(batch)
    # taken in turns from each search, so the small precise repositories and the big collections both show
    seen = {c["repo"].lower() for c in COLLECTIONS}
    for i in range(max((len(b) for b in batches), default=0)):
        for batch in batches:
            if i < len(batch) and batch[i]["repo"].lower() not in seen:
                seen.add(batch[i]["repo"].lower())
                out["results"].append(batch[i])
    out["results"] = out["results"][:per_page]
    return out


def list_skills(target: str) -> dict:
    """The skills inside a repository (one download, kept for an hour)."""
    spec = parse_target(target)
    archive = _open(spec)
    found, repo_lic = _skills_in(archive, spec["repo"])
    if spec["path"]:
        found = [s for s in found if s["path"] == spec["path"] or s["path"].startswith(spec["path"] + "/")]
    if not found:
        raise SkillError(t("no_skills", under=f" ({spec['path']})" if spec["path"] else ""))
    return {"repo": spec["full"], "ref": spec["ref"], "commit": archive.commit, "url": f"https://github.com/{spec['full']}",
            "licence": repo_lic, "skills": found}


def _pick(found: list[dict], names: list[str], under: str) -> list[dict]:
    """The skills the caller means, by path, folder name or the name in SKILL.md."""
    if not found:
        raise SkillError(t("no_skills", under=""))
    if not names:
        here = [s for s in found if s["path"] == under] if under else []
        below = [s for s in found if s["path"].startswith(under + "/")] if under else found
        if len(here or below) == 1:
            return here or below
        raise SkillError(t("say_which", n=len(here or below or found), names=_join(_visible(s["folder"], 60) for s in (below or found)[:30])))
    picks = []
    for name in names:
        key = name.strip().strip("/")
        hits = ([s for s in found if s["path"] == key] or [s for s in found if key in (s["folder"], s["name"])]
                or [s for s in found if key.lower() in (s["path"].lower(), s["folder"].lower(), s["name"].lower())])
        if len(hits) > 1:
            raise SkillError(t("ambiguous", name=_visible(key, 80), paths=_join(_visible(s["path"], 120) for s in hits[:10])))
        if not hits:
            close = difflib.get_close_matches(key, sorted({s["folder"] for s in found} | {s["name"] for s in found}), 5, 0.5)
            raise SkillError(t("no_such_skill", name=_visible(key, 80),
                               hint=t("close", names=_join(_visible(c, 60) for c in close)) if close else ""))
        if hits[0] not in picks:
            picks.append(hits[0])
    return picks


def fetch_skills(target: str, names: list[str] | None = None, as_name: str = "") -> dict:
    """Copy the chosen skill folders into quarantine (resources/skills_inbox/<name>/) with a SOURCE.json.
    Everything is checked before the first file is written; nothing downloaded is run."""
    spec = parse_target(target)
    archive = _open(spec)
    found, repo_lic = _skills_in(archive, spec["repo"])
    picks = _pick(found, list(names or []), spec["path"])
    if as_name and len(picks) != 1:
        raise SkillError(t("as_one"))
    plans, taken = [], set()
    for s in picks:
        name = as_name or s["folder"]
        if not safe_name(name):
            raise SkillError(t("bad_name", name=_visible(name, 80)))
        if (inbox_dir() / name).exists() or name.lower() in taken:
            raise SkillError(t("in_inbox", name=name))
        taken.add(name.lower())
        if s["links"]:
            raise SkillError(t("has_links", name=name, files=_join(_visible(x, 60) for x in s["links"][:5])))
        if s["files"] > MAX_FILES or s["size"] > MAX_SKILL:
            raise SkillError(t("too_big_skill", name=name, files=s["files"], mb=f"{s['size'] / 2**20:.1f}",
                               max_files=MAX_FILES, max_mb=MAX_SKILL // 2**20))
        prefix = "" if s["path"] == "." else s["path"] + "/"
        members = [e["path"] for e in archive.entries if e["kind"] == "file" and e["path"].startswith(prefix)]
        seen: set[str] = set()
        room = len(str(inbox_dir())) + 1 + _room(name) + 1  # the longest folder this tool may later give the skill
        for path in members:
            rel = path[len(prefix):]
            same = unicodedata.normalize("NFC", rel).lower()  # what Windows and macOS see as one and the same name
            if (same in seen or room + len(rel) > PATH_MAX
                    or any(_DEVICE.match(p) or p[-1:] in ". " or re.search(r'[<>:"|?*\x00-\x1f]', p) for p in rel.split("/"))):
                raise SkillError(t("bad_file_name", name=name, file=_visible(rel, 80)))
            seen.add(same)
        plans.append((name, s, prefix, members))
    blobs = archive.read({path for _, _, _, members in plans for path in members})
    repo_file = repo_lic["file"]
    repo_text = archive.read([repo_file]).get(repo_file, b"") if repo_file else b""
    done = []
    for name, s, prefix, members in plans:
        files = {path[len(prefix):]: blobs[path] for path in members}
        own = {o.lower() for o in OWN}  # review.json IS REVIEW.json on Windows and macOS
        skipped = sorted(rel for rel in files if rel.lower() in own)
        for rel in skipped:
            del files[rel]
        licence = dict(s["licence"])
        if licence["from"] == "repo" and repo_text and prefix:  # the licence travels with the skill, as licences ask
            files["REPO-LICENSE.txt"] = repo_text
            licence["file"] = f"REPO-LICENSE.txt (= {repo_file})"
        source = {"name": name, "repo": spec["full"], "ref": spec["ref"], "commit": archive.commit, "path": s["path"],
                  "url": f"https://github.com/{spec['full']}/tree/{archive.commit or spec['ref'] or 'HEAD'}"
                         + ("" if s["path"] == "." else "/" + urllib.parse.quote(s["path"])),
                  "licence": licence, "fetched": _now(), "size": sum(len(b) for b in files.values()),
                  "files": {rel: hashlib.sha256(files[rel]).hexdigest() for rel in sorted(files) if rel != "REPO-LICENSE.txt"},
                  "skipped": skipped}
        files["SOURCE.json"] = (json.dumps(source, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        _write_folder(inbox_dir() / name, files)
        _log(f"skill:{spec['full']}/{s['path']}@{archive.commit[:7] or spec['ref'] or 'HEAD'}", f"https://github.com/{spec['full']}",
             source["size"], licence["id"] or ("NO LICENSE" if not licence["from"] else "see file"), f"resources/skills_inbox/{name}",
             "skill in quarantine: not installed, nothing in it was run")
        done.append({"name": name, "path": s["path"], "files": len(source["files"]), "size": source["size"],
                     "licence": licence, "skipped": skipped})
    return {"repo": spec["full"], "commit": archive.commit, "fetched": done}


def _write_folder(dest: Path, files: dict[str, bytes]) -> None:
    """Write a whole folder under a temporary name, then give it its real name: it appears complete or not at all."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.tmp-{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)  # our own leftover from a run that was killed
    try:
        for rel, data in files.items():
            path = tmp / rel
            if tmp.resolve() not in path.resolve().parents:  # checked before; a second lock on the same door
                raise SkillError(t("unsafe_archive", name=_visible(rel, 80)))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        if dest.exists():  # another fetch of the same name finished meanwhile: keep that one
            raise SkillError(t("in_inbox", name=dest.name))
        try:
            team_config.replace(tmp, dest)
        except OSError:
            if dest.exists():  # Windows says "access denied" and Linux "not empty" when the folder is already there
                raise SkillError(t("in_inbox", name=dest.name)) from None
            raise
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


def _log(identifier: str, source: str, size: int, licence: str, saved_to: str, note: str) -> None:
    """One more line in resources/MANIFEST.md, in the form tools/fetch_resource.py gives it."""
    path = ROOT / "resources" / "MANIFEST.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = ("# Downloaded resources\n\n| Date | Identifier | Source | Size | License | Saved to | Notes |\n"
                "|---|---|---|---|---|---|---|\n")
    cells = [str(dt.date.today()), f"`{identifier}`", source, f"{size / 1e6:.1f} MB", licence, f"`{saved_to}`", note]
    line = "| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |\n"
    try:
        _write(path, text + ("" if text.endswith("\n") else "\n") + line)
    except OSError:
        pass  # the log is open in another program: the download itself is done and recorded in SOURCE.json


# ---------------------------------------------------------------- the machine check

def _visible(text: str, limit: int = 140) -> str:
    """A piece of downloaded text made safe to show: one line, invisible characters spelt out, cut short."""
    out = []
    for c in " ".join(text.split()):
        out.append(f"<U+{ord(c):04X}>" if unicodedata.category(c) in ("Cf", "Cc", "Co", "Cn") else c)
    text = "".join(out)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _hidden(line: str, first: bool) -> bool:
    """Whether a line holds characters that do not show: zero-width, direction controls, tag characters."""
    for i, c in enumerate(line):
        o = ord(c)
        if o < 0x200B and o not in (0x061C, 0x180E):
            continue
        if (o in (0x200B, 0x200E, 0x200F, 0x061C, 0x180E) or 0x202A <= o <= 0x202E or 0x2060 <= o <= 0x2064
                or 0x2066 <= o <= 0x2069 or 0xE0000 <= o <= 0xE007F or (o == 0xFEFF and not (first and i == 0))):
            return True
        if o in (0x200C, 0x200D):  # joiners belong inside emoji and some scripts, not next to plain letters
            before, after = line[i - 1:i], line[i + 1:i + 2]
            if not before or not after or before.isascii() or after.isascii():
                return True
    return False


def _walk(folder: Path) -> tuple[list[str], list[str]]:
    """The files of a quarantined skill (without the check and judgement records) and its links, as relative paths."""
    files, links = [], []
    for base, dirs, names in os.walk(folder, followlinks=False):
        here = Path(base)
        for d in list(dirs):
            p = here / d
            if p.is_symlink() or getattr(p, "is_junction", lambda: False)():
                links.append(p.relative_to(folder).as_posix())
                dirs.remove(d)
        for n in names:
            p = here / n
            rel = p.relative_to(folder).as_posix()
            if p.is_symlink():
                links.append(rel)
            elif rel not in RECORDS:
                files.append(rel)
    return sorted(files), sorted(links)


def _digest(folder: Path) -> str:
    """One value that changes when any file of the skill changes: ties a check to what was checked."""
    files, links = _walk(folder)
    h = hashlib.sha256()
    for rel in files:
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256((folder / rel).read_bytes()).hexdigest().encode() + b"\n")
    h.update("\n".join(links).encode("utf-8"))
    return h.hexdigest()


def _quarantined(name: str) -> Path:
    folder = inbox_dir() / name
    if not safe_name(name) or not folder.is_dir():
        have = sorted(p.name for p in inbox_dir().glob("*") if p.is_dir() and safe_name(p.name)) if inbox_dir().is_dir() else []
        raise SkillError(t("not_in_inbox", name=_visible(name, 80), have=_join(have) or t("none")))
    return folder


def _tokens(text: str) -> list[str]:
    """The words that carry meaning in a description, roughly stemmed; Chinese is cut into pairs of characters."""
    out = []
    for w in re.findall(r"[a-z][a-z0-9+#]*|[\u4e00-\u9fff]+", (text or "").lower()):
        if "\u4e00" <= w[0] <= "\u9fff":
            out += [w[i:i + 2] for i in range(len(w) - 1)] or [w]
            continue
        if w in _STOP:
            continue
        for end, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
            if w.endswith(end) and len(w) - len(end) >= 4:
                w = w[:len(w) - len(end)] + keep
                break
        if len(w) > 1 and w not in _STOP:
            out.append(w)
    return [w for w in out if w not in _STOP]


def _vectors(docs: dict[str, str]) -> dict[str, dict[str, float]]:
    """Each text as weighted words: a word many of the texts share counts for little."""
    bags = {key: set(_tokens(text)) for key, text in docs.items()}
    df: dict[str, int] = {}
    for bag in bags.values():
        for w in bag:
            df[w] = df.get(w, 0) + 1
    n = len(bags)
    return {key: {w: math.log((n + 1) / (df[w] + 1)) + 1 for w in bag} for key, bag in bags.items()}


def _cos(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b[w] for w, v in a.items() if w in b)
    return dot / math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values()))


def _doc(skill: dict) -> str:
    return f"{str(skill.get('name', '')).replace('-', ' ').replace('_', ' ')} {skill.get('description', '')}"


_FENCE = re.compile(r"```([^\n`]*)\n(.*?)```", re.S)
_PY_TAGS = {"python", "py", "python3", "py3", "ipython", "ipython3", "pycon", "jupyter"}
_JS_HINT = re.compile(r"^\s*(import\s[^\n]*\bfrom\s+['\"]|(const|let|var)\s+[\w{\[]|export\s|function\s*\w*\s*\()|\brequire\s*\(|=>"
                      r"|;\s*$", re.M)
_JS_LINE = re.compile(r"^[ \t]*import\s[^\n]*\bfrom\s+['\"][^\n]*$|^[^\n]*\brequire\s*\([^\n]*$", re.M)


def _fence_tag(info: str) -> str:
    """The language of a fenced block from its first line ("```python title=x" → "python", "```{py}" → "py")."""
    words = info.strip().strip("{}").split()
    return words[0].lower().strip("{}.,") if words else ""


def _packages(texts: dict[str, str], local: set[str]) -> list[str]:
    """Python packages the skill expects: what its scripts import and what its text says to pip install."""
    std, found = set(getattr(sys, "stdlib_module_names", ())), set()
    for rel, text in texts.items():
        ext = posixpath.splitext(rel)[1].lower()
        if ext == ".py":
            code = text
        elif ext in (".md", ".markdown", ".txt", ".rst", ""):
            # in prose "import" is just a word; and only Python examples name Python packages
            code = "\n".join(body for tag, body in _FENCE.findall(text)
                             if _fence_tag(tag) in _PY_TAGS or (not _fence_tag(tag) and not _JS_HINT.search(body)))
        else:
            code = ""
        code = _JS_LINE.sub("", code)  # `import fs from 'fs'` and require(...) are JavaScript, whatever the block says
        for a, b in _IMPORT.findall(code):
            for mod in ([a] if a else [x.strip().split(".")[0] for x in b.split(",")]):
                if mod and mod not in std and mod not in local and not mod.startswith("_"):
                    found.add(IMPORT_AS.get(mod, mod.lower()))
        if posixpath.basename(rel).lower().startswith("requirements") and ext == ".txt":
            lines = [re.sub(r"\s+", "", x.split("#")[0].split(";")[0]) for x in text.splitlines()]
        else:  # the words after "pip install", up to where the sentence goes on
            lines = [x for m in _PIP.finditer(text)
                     for x in m.group(1).split()[:next((i for i, w in enumerate(m.group(1).split()) if w.lower() in _PROSE), None)]]
        skip = False
        for word in lines:
            word = word.strip("\"'`,()")
            if skip or word.startswith("-") or "://" in word or "/" in word:
                skip = word in ("-r", "-c", "-e", "-f", "-i", "--index-url", "--extra-index-url", "--find-links", "-n", "--name", "-p")
                continue
            m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]{0,60}?)(\[[\w,.-]+\])?([<>=!~].*)?$", word)
            if m and re.search(r"[A-Za-z]", m.group(1)) and m.group(1).lower() not in std:
                found.add(m.group(1).lower())
    return sorted(found)[:60]


def _reserved() -> dict[str, str]:
    """Names a skill must not have, in lower case, each with what it already is."""
    out = {n: "builtin" for n in BUILTIN_COMMANDS}
    out.update({n: "team" for n in TEAM_NAMES})
    for kind, folder in (("command", ROOT / ".claude" / "commands"), ("agent", ROOT / ".claude" / "agents")):
        try:
            out.update({p.stem.lower(): kind for p in folder.glob("*.md") if p.is_file()})
        except OSError:
            pass
    return out


def vet(name: str) -> dict:
    """The static check of a quarantined skill. Reads every file, runs none; the result goes to VET.json."""
    result = _vet(name)
    _write_json(_quarantined(name) / "VET.json", result)
    return result


def _vet(name: str) -> dict:
    """The check itself, without writing anything (install() runs it again and trusts only its own answer)."""
    folder = _quarantined(name)
    files, links = _walk(folder)
    findings: list[dict] = []
    counts: dict[tuple[str, str], int] = {}

    def add(rule: str, level: str, file: str = "", line: int = 0, text: str = "") -> None:
        counts[(rule, file)] = seen = counts.get((rule, file), 0) + 1
        if seen <= 3:  # the first few of a kind say enough; the rest are counted
            findings.append({"rule": rule, "level": level, "file": file, "line": line, "text": _visible(text), "more": 0})
        else:
            next(f for f in findings if f["rule"] == rule and f["file"] == file)["more"] += 1

    for rel in links:
        add("link", "blocked", rel)
    for rel in files + links:  # a name can hide text too, or show a different file than the real one
        if not rel.isascii() and _hidden(rel, False):
            add("hidden_text", "blocked", rel)
    skill_md = folder / "SKILL.md"
    head, has_md = "", skill_md.is_file() and not skill_md.is_symlink()  # a link could point at a private file
    if has_md:
        with skill_md.open("rb") as f:  # only the head matters here; the whole file is read below
            head = f.read(20000 * 4).decode("utf-8", "replace")
    meta, keys = _front(head), _front_keys(_front_block(head))
    shown = meta.get("name") or name
    if not has_md:
        add("no_skill_md", "blocked")
    else:
        ident = _id_of(folder)  # the name install() goes by: the check must not promise an install that will fail
        if not re.match(r"^[\w.-]{1,80}$", shown) or not ident or not team_config._SKILL.match(ident):
            # also a quoted name with a backslash ("ne\x78t"): a YAML reader may decode it to another (reserved) name
            add("bad_name", "blocked", "SKILL.md", text=shown)
        elif shown != name:
            add("name_differs", "info", "SKILL.md", text=shown)
        if not meta.get("description"):
            add("no_description", "caution", "SKILL.md")
        twice = sorted({k for k in keys if keys.count(k) > 1})
        if twice:
            add("duplicate_key", "caution", "SKILL.md", text=_join(twice))
        if "hooks" in keys:
            add("skill_hooks", "blocked", "SKILL.md", text=meta.get("hooks", ""))
        if "allowed-tools" in keys:
            tools = meta.get("allowed-tools", "?")  # "?": written in a form this tool cannot read, so assume the worst
            add("allowed_tools", "caution" if re.search(r"bash|write|edit|\*|shell|\?", tools, re.I) else "info",
                "SKILL.md", text=tools)
        odd, unknown = _front_check(head)
        for n, line in odd:
            add("front_matter", "blocked", "SKILL.md", n, line)
        if unknown:
            add("unknown_field", "info", "SKILL.md", text=_join(unknown[:10]))
        reserved = _reserved()  # the folder name counts too: Claude Code uses it when SKILL.md has no name
        taken = [x for x in dict.fromkeys((name, shown)) if x.lower() in reserved]
        if taken:
            add("reserved_name", "blocked", "SKILL.md", text=_join(taken))

    def top(pattern: re.Pattern) -> tuple[str, str] | None:
        for rel in files:
            if "/" not in rel and pattern.match(rel):
                return rel, (folder / rel).read_text(encoding="utf-8", errors="replace")[:300_000]
        return None

    repo_file = folder / "REPO-LICENSE.txt"
    repo_lic = ("REPO-LICENSE.txt", repo_file.read_text(encoding="utf-8", errors="replace")[:300_000]) if repo_file.is_file() else None
    licence = _licence(top(_LICENCE_FILE), meta.get("license", ""), repo_lic)
    if not licence["from"]:
        add("no_licence", "caution")
    elif licence["id"] in ("", "proprietary"):
        add("licence_unclear", "caution", licence["file"])
    if licence["non_commercial"]:
        add("non_commercial", "info", licence["file"])

    texts: dict[str, str] = {}
    scripts, types, size = [], {}, 0
    for rel in files:
        path, parts = folder / rel, rel.lower().split("/")
        ext = posixpath.splitext(parts[-1])[1]
        types[ext or "(none)"] = types.get(ext or "(none)", 0) + 1
        size += path.stat().st_size
        if parts[-1] in CONFIG_FILES or CONFIG_DIRS & set(parts[:-1]):
            add("config_file", "blocked", rel)
        if ext in EXEC_EXT:
            add("binary", "caution", rel)
        elif ext in ARCHIVE_EXT:
            add("archive", "caution", rel)
        elif ext in PICKLE_EXT:
            add("pickle", "caution", rel)
        if ext in EXEC_EXT | ARCHIVE_EXT | PICKLE_EXT | MEDIA_EXT:
            continue
        with path.open("rb") as f:
            data = f.read(SCAN_BYTES + 1)
        if b"\x00" in data[:8192]:
            add("binary", "caution", rel)
            continue
        if len(data) > SCAN_BYTES:
            add("big_file", "caution", rel)
        texts[rel] = data[:SCAN_BYTES].decode("utf-8", "replace")
        kind = SCRIPT_EXT.get(ext) or ("script" if texts[rel].startswith("#!") else "")
        if kind:
            scripts.append({"file": rel, "kind": kind, "lines": texts[rel].count("\n") + 1})

    urls: dict[str, str] = {}
    outside, missing, secrets, other = set(), set(), set(), set()
    for rel, text in texts.items():
        is_code = posixpath.splitext(rel)[1].lower() in SCRIPT_EXT or text.startswith("#!")
        lines = text.split("\n")
        for rule, level, pattern, where in _RULES:
            if (where == "code" and not is_code) or (where == "skill" and rel != "SKILL.md"):
                continue
            for m in pattern.finditer(text):
                n = text.count("\n", 0, m.start())
                add(rule, level, rel, n + 1, lines[n][max(0, m.start() - text.rfind("\n", 0, m.start()) - 61):][:200])
                if counts[(rule, rel)] > 40:
                    break
        for n, line in enumerate(lines):
            if not line.isascii() and _hidden(line, n == 0):
                add("hidden_text", "blocked", rel, n + 1, line)
            if len(line) >= 240 and not rel.lower().endswith((".ipynb", ".svg")) and "base64," not in line and _BLOB.search(line):
                add("base64_blob", "caution", rel, n + 1, line)
        for m in _URL.finditer(text):
            urls.setdefault(m.group(0).rstrip(".,;:!?*"), rel)
        here = posixpath.dirname(rel)
        for m in _UP.finditer(text):  # ../something: does it leave the skill folder?
            ref = m.group(0).replace("\\", "/")
            if posixpath.normpath(posixpath.join(here, ref)).startswith(".."):
                outside.add(ref)
        if "CLAUDE_PLUGIN_ROOT" in text:
            outside.add("${CLAUDE_PLUGIN_ROOT}")
        if rel.lower().endswith((".md", ".markdown")):
            for m in _SIDE.finditer(text):
                ref = m.group(1).rstrip(".")
                if "*" not in ref and not any((folder / base / ref).exists() for base in (here, "")):
                    missing.add(ref)
        secrets.update(m.group(1) for m in _ENV.finditer(text))
        other.update(label for label, pattern in OTHER_NEEDS.items() if re.search(pattern, text, re.I))
    for rule, refs in (("outside_files", outside), ("missing_files", missing)):
        if refs:
            add(rule, "caution", text=_join(sorted(refs)[:10]))
    # mentioning a settings file matters only when nothing stronger was found about it in the same file
    findings = [f for f in findings if not (f["rule"] == "mentions_config" and ("edit_config", f["file"]) in counts)]
    if "allowed-tools" in keys:  # a command that runs on opening, with tools that are not asked about: no prompt at all
        for f in findings:
            if f["rule"] == "auto_command":
                f.update(rule="auto_command_tools", level="blocked")

    installed = _all_skills()
    clashes = sorted({s["id"] for s in installed if shown in (s["name"], s["id"]) or name in (s["name"], s["id"])})
    if clashes:
        add("name_clash", "caution", text=_join(clashes))
    docs = {s["id"]: _doc(s) for s in installed if s.get("description")}
    docs["\0new"] = _doc({"name": shown, "description": meta.get("description", "")})
    vectors = _vectors(docs)
    described = {s["id"]: s for s in installed}
    duplicates = sorted(({"id": key, "score": round(_cos(vectors["\0new"], vec), 2),
                          "description": described[key].get("description", "")[:160]}
                         for key, vec in vectors.items() if key != "\0new"), key=lambda d: -d["score"])
    duplicates = [d for d in duplicates if d["score"] >= SIM_NEAR][:8] if meta.get("description") else []

    worst = max((LEVELS.index(f["level"]) for f in findings), default=-1)
    result = {
        "name": name, "skill_name": shown, "description": meta.get("description", "")[:400], "time": _now(),
        "digest": _digest(folder), "verdict": "blocked" if worst == 2 else "caution" if worst == 1 else "ok",
        "findings": sorted(findings, key=lambda f: -LEVELS.index(f["level"])), "licence": licence,
        "files": len(files), "size": size, "types": dict(sorted(types.items(), key=lambda kv: -kv[1])),
        "scripts": scripts, "needs": {"python": _packages(texts, {posixpath.splitext(r.split("/")[-1])[0] for r in files}
                                                          | {r.split("/")[0] for r in files if "/" in r}),
                                      "other": sorted(other)},
        "secrets": sorted(secrets)[:30], "urls": [{"url": _visible(u, 200), "file": f} for u, f in sorted(urls.items())[:200]],
        "clashes": clashes, "duplicates": duplicates,
    }
    return result


def explain(finding: dict) -> str:
    """One finding as a plain sentence in the user's language (the dashboard shows these)."""
    table = TEXT[lang()]
    text = table.get("f_" + str(finding.get("rule")), _visible(str(finding.get("rule")), 40))
    where = _visible(str(finding.get("file") or ""), 120)  # a file name comes from the download too
    if where and finding.get("line"):
        where += " " + table["line"].format(n=finding["line"])
    quoted = "：「{}」" if table is TEXT["zh"] else ': "{}"'
    text += (f" — {where}" if where else "") + (quoted.format(_visible(str(finding["text"]), 200)) if finding.get("text") else "")
    return text + (" " + table["more"].format(n=finding["more"]) if finding.get("more") else "")


# ---------------------------------------------------------------- the agent's judgement

def review(name: str, verdict: str, why: str, instead_of: str = "", for_stages: list[int] | None = None) -> dict:
    """Store the skill-scout's judgement next to the machine check. This tool only checks its form."""
    folder = _quarantined(name)
    why = " ".join(why.split()) if isinstance(why, str) else ""  # the dashboard may hand over anything
    if verdict not in VERDICTS:
        raise SkillError(f"--verdict: {' | '.join(VERDICTS)}")
    if not why or len(why) > 500:
        raise SkillError(t("why_empty"))
    given = list(for_stages) if isinstance(for_stages, (list, tuple)) else [] if for_stages is None else [for_stages]
    if any(type(s) is not int or s not in STAGES for s in given):  # checked before sorting: "1" and 2 cannot be sorted
        raise SkillError(t("bad_stage"))
    stages = sorted(set(given))
    instead_of = instead_of if isinstance(instead_of, str) else ""
    if instead_of and instead_of not in {s["id"] for s in _all_skills()}:
        raise SkillError(t("not_installed_id", ids=_visible(instead_of, 80)))
    if verdict == "duplicate" and not instead_of:
        raise SkillError(t("dup_needs"))
    result = {"name": name, "verdict": verdict, "why": why, "instead_of": instead_of, "for_stages": stages,
              "time": _now(), "digest": _digest(folder)}
    _write_json(folder / "REVIEW.json", result)
    return result


# ---------------------------------------------------------------- installing and removing

def _records() -> dict:
    data = _read_json(ROOT / "resources" / "skills_installed.json") or {}
    skills = data.get("skills")
    return {k: v for k, v in skills.items() if isinstance(v, dict) and safe_name(str(k))} if isinstance(skills, dict) else {}


def _save_records(skills: dict) -> None:
    _write_json(ROOT / "resources" / "skills_installed.json", {
        "_note": "Skills installed by tools/skills.py and where they came from. Written by that tool; do not edit by hand.",
        "version": 1, "skills": skills})


def _move(src: Path, dst: Path) -> None:
    """Move a folder. Across drives that is: copy, compare, then take the original away."""
    try:
        team_config.replace(src, dst)
        return
    except PermissionError:
        raise
    except OSError:
        pass  # another drive (a personal skill folder often is)
    tmp = dst.parent / f".{dst.name}.tmp-{os.getpid()}"
    try:
        shutil.copytree(src, tmp)
        if _digest(tmp) != _digest(src):
            raise OSError("copy differs from the original")
        team_config.replace(tmp, dst)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(src, ignore_errors=True)


def _refresh_inventory() -> None:
    """Put the present skill list into the inventory cache, so the dashboard shows the change without
    looking at the model command-line tools again (that takes many seconds)."""
    found = _all_skills()
    try:
        with inventory._lock:
            if inventory._memory:
                inventory._memory["skills"] = found
        cached = _read_json(inventory.CACHE)
        if cached and "skills" in cached:
            cached["skills"] = found
            _write(inventory.CACHE, json.dumps(cached, ensure_ascii=False, indent=1))
    except OSError:
        pass  # the cache only saves time


def _hand_over(lead: str) -> str:
    """Give the change to a lead that is not Claude (it reads copies made by tools/adapt.py). Returns a note."""
    if lead == "claude":
        return ""
    try:
        import adapt
        adapt.apply(lead)
        return t("adapt_note", lead=team_config.LEADS[lead]["label"])
    except Exception as e:  # the skill itself is in place; only the copy for the other lead is missing
        return t("adapt_fail", why=f"{type(e).__name__}: {e}"[:160])


def _id_of(folder: Path) -> str | None:
    """The id tools/inventory.py will give this skill (the name in SKILL.md, else the folder name)."""
    item = inventory._skill(folder / "SKILL.md", "project", "")
    return item["id"] if item else None


def install(name: str, scope: str = "project", equip: bool = False, yes: bool = False) -> dict:
    """Move a checked skill out of quarantine into place. Without `yes` it only says what would happen."""
    if scope not in ("project", "personal"):
        raise SkillError("--scope: project | personal")
    folder = _quarantined(name)
    checked = _read_json(folder / "VET.json")  # only shows that the check was run (and seen) for these very files
    if not checked or checked.get("verdict") not in ("ok", "caution", "blocked"):
        raise SkillError(t("need_vet", name=name))
    if checked.get("digest") != _digest(folder):
        raise SkillError(t("vet_stale", name=name))
    fresh = _vet(name)  # the decision rests on a check made now, never on a record file anyone could have edited
    if fresh["verdict"] == "blocked":
        why = _join((explain(f) for f in fresh["findings"] if f["level"] == "blocked"), strong=True)
        raise SkillError(t("blocked_no_install", name=name, why=why[:600]))
    lic = fresh["licence"]
    licence_note = ("none" if not lic.get("from") else "non_commercial" if lic.get("non_commercial")
                    else "unclear" if lic.get("id") in ("", "proprietary") else "")
    skill_id = _id_of(folder)
    if not skill_id or not team_config._SKILL.match(skill_id):
        raise SkillError(t("unusable", name=name))
    target = skills_dir(scope) / name
    if target.exists() or target.is_symlink():
        raise SkillError(t("exists", path=_shown(scope, name), name=name))
    mine = _records().get(name)
    if mine:  # installed by this tool under the same name in the other scope: its record must not be lost
        raise SkillError(t("exists", path=str(mine.get("path") or name), name=name))
    for s in _all_skills():
        if s["id"] == skill_id and s["source"] in ("project", "personal"):
            raise SkillError(t("id_taken", id=skill_id, path=s["path"]))
    for base, _, names in os.walk(folder):  # where it goes may be deeper than where it is (the home folder)
        for n in names:
            rel = (Path(base) / n).relative_to(folder)
            if len(str(target / rel)) + 14 > PATH_MAX:  # 14: the temporary name used when it is copied to another drive
                raise SkillError(t("too_long", path=_shown(scope, name), file=_visible(rel.as_posix(), 80)))
    judged = _read_json(folder / "REVIEW.json")
    if judged and (judged.get("verdict") not in VERDICTS or judged.get("digest") != checked["digest"]):
        judged = None  # a judgement about other files than these
    equipped = team_config.load()["skills"]["equipped"]
    state = "no" if not equip else "already" if skill_id in equipped else "full" if len(equipped) >= team_config.SLOTS else "yes"
    source = _read_json(folder / "SOURCE.json") or {}
    needs = checked.get("needs") if isinstance(checked.get("needs"), dict) else {}
    out = {"name": name, "id": skill_id, "scope": scope, "from": f"resources/skills_inbox/{name}", "to": _shown(scope, name),
           "verdict": fresh["verdict"], "review": _judgement(judged) if judged else None,
           "equip": state, "used": len(equipped), "slots": team_config.SLOTS,
           "needs": [str(x) for x in _list(needs.get("python"))], "licence_note": licence_note, "installed": False, "notes": []}
    if not yes:
        return out
    _write_json(folder / "VET.json", fresh)  # the record that travels with the skill is the check that let it in
    checked = fresh
    target.parent.mkdir(parents=True, exist_ok=True)
    _move(folder, target)
    lic = source.get("licence") if isinstance(source.get("licence"), dict) else checked.get("licence")
    lic = lic if isinstance(lic, dict) else {}
    records = _records()
    records[name] = {"id": skill_id, "scope": scope, "path": _shown(scope, name), "repo": str(source.get("repo", "")),
                     "url": str(source.get("url", "")), "ref": str(source.get("ref", "")), "commit": str(source.get("commit", "")),
                     "skill_path": str(source.get("path", "")), "licence": lic, "vet": checked["verdict"], "vet_time": str(checked.get("time", "")),
                     "review": out["review"], "installed": _now(), "files": _num(checked.get("files")), "size": _num(checked.get("size"))}
    try:
        _save_records(records)
    except OSError:
        _move(target, folder)  # without the record this tool could never take it out again: undo
        raise
    commit = str(source.get("commit", ""))[:7]
    _log(f"skill:{source.get('repo') or 'local'}/{source.get('path') or name}" + (f"@{commit}" if commit else ""),
         f"https://github.com/{source['repo']}" if source.get("repo") else "local folder", _num(checked.get("size")),
         str(lic.get("id") or ("NO LICENSE" if not lic.get("from") else "see file")), _shown(scope, name),
         f"skill installed by tools/skills.py; machine check: {checked['verdict']}"
         + (f"; judged: {judged['verdict']}" if judged else "") + ("" if lic.get("from") else "; NO LICENSE = do not redistribute"))
    cfg = team_config.load()  # read again just before writing: the dashboard may have changed it meanwhile
    if state == "yes":
        equipped = cfg["skills"]["equipped"]
        if skill_id in equipped:
            out["equip"] = "already"
        elif len(equipped) >= team_config.SLOTS:
            out["equip"] = "full"
        else:
            cfg["skills"]["equipped"] = equipped + [skill_id]
            try:
                team_config.save(cfg)
                out["equip"], out["used"] = "done", len(equipped) + 1
            except (ValueError, OSError) as e:
                out["equip"] = "no"
                out["notes"].append(f"team.json: {e}")
    _refresh_inventory()
    note = _hand_over(cfg["lead"])
    if note:
        out["notes"].append(note)
    out["installed"] = True
    return out


def remove(name: str, yes: bool = False) -> dict:
    """Take out a skill this tool installed: the folder goes back to quarantine, nothing is deleted."""
    records = _records()
    record = records.get(name)
    if not record:
        raise SkillError(t("not_ours", name=_visible(name, 80), have=_join(sorted(records)) or t("none")))
    scope = "personal" if record.get("scope") == "personal" else "project"
    path, back = skills_dir(scope) / name, inbox_dir() / name
    if back.exists():  # fetched again in the meantime: keep both
        back = inbox_dir() / _removed_name(name)
    cfg = team_config.load()
    skill_id = str(record.get("id") or name)
    out = {"name": name, "id": skill_id, "from": _shown(scope, name), "to": f"resources/skills_inbox/{back.name}",
           "present": path.is_dir(), "unequip": skill_id in cfg["skills"]["equipped"], "removed": False, "notes": []}
    if not yes:
        return out
    if out["present"]:
        back.parent.mkdir(parents=True, exist_ok=True)
        _move(path, back)
    del records[name]
    _save_records(records)
    cfg = team_config.load()  # read again just before writing: the dashboard may have changed it meanwhile
    if skill_id in cfg["skills"]["equipped"]:
        out["unequip"] = True
        cfg["skills"]["equipped"] = [s for s in cfg["skills"]["equipped"] if s != skill_id]
        try:
            team_config.save(cfg)
        except (ValueError, OSError) as e:
            out["notes"].append(f"team.json: {e}")
    _refresh_inventory()
    note = _hand_over(cfg["lead"])
    if note:
        out["notes"].append(note)
    out["removed"] = True
    return out


# ---------------------------------------------------------------- for the dashboard and the lead

def installed() -> list[dict]:
    """The skills this tool installed, with where they came from and whether they are equipped.
    (Every skill on this computer, however it got there, is in tools/inventory.py.)"""
    equipped = team_config.load()["skills"]["equipped"]
    out = []
    for name, r in sorted(_records().items()):
        scope = "personal" if r.get("scope") == "personal" else "project"
        out.append({"name": name, "id": str(r.get("id") or name), "scope": scope, "path": _shown(scope, name),
                    "repo": str(r.get("repo", "")), "url": str(r.get("url", "")), "commit": str(r.get("commit", "")),
                    "licence": r.get("licence") if isinstance(r.get("licence"), dict) else {}, "vet": str(r.get("vet", "")),
                    "review": r.get("review") if isinstance(r.get("review"), dict) else None, "installed": str(r.get("installed", "")),
                    "equipped": str(r.get("id") or name) in equipped, "present": (skills_dir(scope) / name / "SKILL.md").is_file()})
    return out


_FRESH_VET: dict = {}  # (folder name, digest of its files) -> (when, the check made on those exact files)


def inbox() -> list[dict]:
    """The skills waiting in quarantine, each with its machine check and the skill-scout's judgement (if made)."""
    out = []
    for folder in sorted(inbox_dir().glob("*")) if inbox_dir().is_dir() else []:
        if not folder.is_dir() or not safe_name(folder.name):
            continue
        try:
            source, checked, judged = (_read_json(folder / n) or {} for n in ("SOURCE.json", "VET.json", "REVIEW.json"))
            digest = _digest(folder) if checked or judged else ""
            meta = _front((folder / "SKILL.md").read_text(encoding="utf-8", errors="replace")) if (folder / "SKILL.md").is_file() else {}
            item: dict = {"name": folder.name, "path": f"resources/skills_inbox/{folder.name}", "repo": str(source.get("repo", "")),
                          "url": str(source.get("url", "")), "commit": str(source.get("commit", "")), "fetched": str(source.get("fetched", "")),
                          "licence": source.get("licence") if isinstance(source.get("licence"), dict) else {},
                          "description": meta.get("description", "")[:400], "vet": None, "review": None}
            if checked.get("verdict") in ("ok", "caution", "blocked"):
                if checked.get("digest") == digest:
                    # VET.json only shows that the check was run for these files; what it found is anyone's to
                    # edit (a skill may even ask for that). So show the check made now, as install() trusts only that.
                    try:
                        # The dashboard asks every few seconds and a big skill takes seconds to check: reuse a check of
                        # these exact files for a minute (what else is installed can change, so not for longer).
                        now = dt.datetime.now().timestamp()
                        when, fresh = _FRESH_VET.get((folder.name, digest), (0.0, None))
                        if fresh is None or now - when > 60:
                            fresh = _vet(folder.name)
                            _FRESH_VET[(folder.name, digest)] = (now, fresh)
                        checked = {**fresh, "time": checked.get("time", ""), "digest": digest}
                    except (SkillError, ValueError):
                        checked = {**checked, "digest": None}  # cannot check it now: show it as out of date
                found = [f for f in _list(checked.get("findings")) if isinstance(f, dict)]
                needs = checked.get("needs") if isinstance(checked.get("needs"), dict) else {}
                item["vet"] = {"verdict": checked["verdict"], "time": str(checked.get("time", "")), "stale": checked.get("digest") != digest,
                               "reasons": [{"level": f.get("level"), "text": explain(f)} for f in found if f.get("level") in ("blocked", "caution")],
                               "needs": {"python": _list(needs.get("python")), "other": _list(needs.get("other"))},
                               "scripts": len(_list(checked.get("scripts"))),
                               "duplicates": [d for d in _list(checked.get("duplicates")) if isinstance(d, dict)],
                               "licence": checked.get("licence") if isinstance(checked.get("licence"), dict) else {}}
            if judged.get("verdict") in VERDICTS:
                item["review"] = {**_judgement(judged), "stale": judged.get("digest") != digest}
            item["installable"] = bool(item["vet"]) and not item["vet"]["stale"] and item["vet"]["verdict"] != "blocked"
            out.append(item)
        except OSError:
            continue  # a folder that is being written or moved right now
    return out


def overlaps() -> list[dict]:
    """Groups of installed skills whose descriptions say nearly the same thing (compared by words, no model)."""
    found = [s for s in _all_skills() if s.get("description")]
    vectors = _vectors({s["id"]: _doc(s) for s in found})
    ids = sorted(vectors)
    group = {i: i for i in ids}

    def root(i: str) -> str:
        while group[i] != i:
            i = group[i]
        return i

    pairs = []
    for n, a in enumerate(ids):
        for b in ids[n + 1:]:
            score = _cos(vectors[a], vectors[b])
            if score >= SIM_SAME:
                pairs.append((a, b, score))
                group[root(a)] = root(b)
    out = []
    for r in sorted({root(i) for a, b, _ in pairs for i in (a, b)}):
        members = [i for i in ids if root(i) == r]
        scores = [s for a, b, s in pairs if root(a) == r]
        shared = set.intersection(*(set(vectors[i]) for i in members))
        out.append({"skills": members, "score": round(sum(scores) / len(scores), 2),
                    "shared": sorted(shared, key=lambda w: -vectors[members[0]][w])[:6]})
    return sorted(out, key=lambda g: -g["score"])


def check_loadout(data: object) -> tuple[dict, list[str]]:
    """A well-formed copy of recommended loadouts, and what was wrong with what was given."""
    slots, problems = team_config.SLOTS, []
    out: dict = {"made": _now(), "for": "", "loadouts": [], "not_suitable": [], "overlaps": []}
    if not isinstance(data, dict):
        return out, [t("lo_object")]
    known = {s["id"] for s in _all_skills()}
    unknown: list[str] = []

    def text(value: object, limit: int, where: str) -> str:
        value = " ".join(value.split()) if isinstance(value, str) else ""
        if len(value) > limit:
            problems.append(t("lo_why", where=where, n=limit))
        return value[:limit]

    def ids(items: object, where: str, limit: int) -> list[dict]:
        rows = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
                problems.append(t("lo_item", where=where))
                continue
            if item["id"] not in known:
                unknown.append(item["id"])
            rows.append({"id": item["id"], "why": text(item.get("why", ""), limit, f"{where} / {item['id'][:60]}")})
        return rows

    purpose = data.get("for")
    if not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 200:
        problems.append(t("lo_for"))
    else:
        out["for"] = " ".join(purpose.split())
    sets = data.get("loadouts")
    if not isinstance(sets, list) or not 1 <= len(sets) <= 3:
        problems.append(t("lo_count"))
        sets = []
    for i, one in enumerate(sets, 1):
        one = one if isinstance(one, dict) else {}
        name = one.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 40:
            problems.append(t("lo_name", i=i))
            name = ""
        rows = ids(one.get("skills"), name or str(i), 200)
        if not isinstance(one.get("skills"), list) or not 1 <= len(one["skills"]) <= slots:
            problems.append(t("lo_skills", i=i, slots=slots))
        for twice in sorted({r["id"] for r in rows if sum(x["id"] == r["id"] for x in rows) > 1}):
            problems.append(t("lo_twice", i=i, id=twice[:60]))
        out["loadouts"].append({"name": " ".join(name.split()), "why": text(one.get("why", ""), 300, name or str(i)), "skills": rows})
    for key, limit in (("not_suitable", 50), ("overlaps", 20)):
        if not isinstance(data.get(key, []), list) or len(data.get(key, [])) > limit:
            problems.append(t("lo_list", field=key, n=limit))
    out["not_suitable"] = ids(data.get("not_suitable", []), "not_suitable", 200)[:50]
    for one in data.get("overlaps", []) if isinstance(data.get("overlaps", []), list) else []:
        members = one.get("skills") if isinstance(one, dict) else None
        if not isinstance(members, list) or len(members) < 2 or not all(isinstance(m, str) and m for m in members):
            problems.append(t("lo_group"))
            continue
        unknown += [m for m in members if m not in known]
        out["overlaps"].append({"skills": members[:slots * 2], "note": text(one.get("note", ""), 300, "overlaps")})
    out["overlaps"] = out["overlaps"][:20]
    if unknown:
        problems.append(t("lo_unknown", ids=_join(sorted({u[:60] for u in unknown}))))
    return out, problems


def save_loadout(source: Path | str | dict) -> dict:
    """Check the lead's recommended loadouts (a JSON file, or the data itself) and store them in
    resources/loadout.json. Raises SkillError (and stores nothing) when anything is wrong.
    team.json is never touched here."""
    if not isinstance(source, (str, os.PathLike)):
        data: object = source  # already parsed (the dashboard); check_loadout says what is wrong with it
    else:
        try:
            data = json.loads(Path(source).read_text(encoding="utf-8-sig"))
        except OSError:
            raise SkillError(t("no_file", path=source)) from None
        except ValueError as e:
            raise SkillError(t("bad_loadout", why=f"JSON: {e}")) from None
    clean, problems = check_loadout(data)
    if problems:
        raise SkillError(t("bad_loadout", why=_join(dict.fromkeys(problems), strong=True)))
    _keep_previous()
    _write_json(ROOT / "resources" / "loadout.json", clean)
    return clean


def _keep_previous() -> bool:
    """The loadouts in force become resources/loadout.previous.json (one step of undo by hand)."""
    path = ROOT / "resources" / "loadout.json"
    if not path.is_file():
        return False
    team_config.replace(path, path.with_name("loadout.previous.json"))
    return True


def loadout() -> dict | None:
    """The recommended loadouts in force, or None. Skills that are no longer installed are named in "missing"."""
    data = _read_json(ROOT / "resources" / "loadout.json")
    if not data or not isinstance(data.get("loadouts"), list):
        return None
    known = {s["id"] for s in _all_skills()}
    workflow = [s for s in WORKFLOW if s in known]
    sets = []
    for one in data["loadouts"][:3]:
        if isinstance(one, dict) and isinstance(one.get("skills"), list):
            rows = [{"id": r["id"], "why": str(r.get("why", ""))} for r in one["skills"]
                    if isinstance(r, dict) and isinstance(r.get("id"), str)][:team_config.SLOTS]
            sets.append({"name": str(one.get("name", "")), "why": str(one.get("why", "")), "skills": rows,
                         "missing": [r["id"] for r in rows if r["id"] not in known],
                         # applying this set would take these workflow skills out of the equip bar
                         "leaves_out": [s for s in workflow if s not in {r["id"] for r in rows}]})

    def rows_of(key: str) -> list:
        return [x for x in data.get(key, []) if isinstance(x, dict)] if isinstance(data.get(key), list) else []

    return {"made": str(data.get("made", "")), "for": str(data.get("for", "")), "loadouts": sets,
            "not_suitable": rows_of("not_suitable"), "overlaps": rows_of("overlaps"), "workflow": workflow}


def workflow_skills() -> list[str]:
    """The skills the research stages use (CLAUDE.md names them) that are installed on this computer."""
    known = {s["id"] for s in _all_skills()}
    return [s for s in WORKFLOW if s in known]


def status() -> dict:
    cfg, plan = team_config.load(), loadout()
    return {"inbox": inbox(), "installed": installed(),
            "loadout": {"made": plan["made"], "for": plan["for"], "names": [s["name"] for s in plan["loadouts"]]} if plan else None,
            "slots": {"used": len(cfg["skills"]["equipped"]), "total": team_config.SLOTS},
            "workflow": plan["workflow"] if plan else workflow_skills()}


def mtime() -> float:
    """Changes whenever a skill is fetched, checked, installed or removed, or the loadouts change (for the dashboard's polling)."""
    newest = 0.0
    paths = [ROOT / "resources" / "skills_installed.json", ROOT / "resources" / "loadout.json", inbox_dir()]
    paths += [p / n for p in (inbox_dir().glob("*") if inbox_dir().is_dir() else []) for n in ("VET.json", "REVIEW.json")]
    for path in paths:
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            pass
    return newest


# ---------------------------------------------------------------- command line

def _print_vet(r: dict) -> None:
    print(t("vet_head", name=r["name"], verdict=t("v_" + r["verdict"])))
    for f in r["findings"]:
        print(f"  [{t('l_' + f['level'])}] {explain(f)}")
    print(f"  {t('licence')}: {_licence_word(r['licence'])}")
    if r["scripts"]:
        print(t("scripts", n=len(r["scripts"])))
        for s in r["scripts"][:30]:
            print(f"  {_visible(s['file'], 120)} ({s['kind']}, {s['lines']})")
    if r["needs"]["python"]:
        print(t("needs", names=_join(r["needs"]["python"])))
    if r["needs"]["other"]:
        print(t("needs_other", names=_join(r["needs"]["other"])))
    if r["secrets"]:
        print(t("secrets", names=_join(r["secrets"])))
    if r["urls"]:
        hosts: dict[str, int] = {}
        for u in r["urls"]:
            host = urllib.parse.urlsplit(u["url"]).hostname or "?"
            hosts[host] = hosts.get(host, 0) + 1
        print(t("urls", n=len(r["urls"]), hosts=_join(f"{h} ×{n}" for h, n in sorted(hosts.items(), key=lambda kv: -kv[1])[:15])))
    if r["duplicates"]:
        print(t("dups"))
        for d in r["duplicates"]:
            print(t("dup_row", id=d["id"], score=f"{d['score']:.2f}", desc=_visible(d["description"], 90)))
    print(t("vet_saved", name=r["name"]))


def _print_loadout(plan: dict) -> None:
    print(t("lo_head", made=plan["made"], purpose=plan["for"]))
    for one in plan["loadouts"]:
        print(t("lo_set", name=one["name"], why=one["why"]))
        for row in one["skills"]:
            print(t("lo_skill", id=row["id"], why=row["why"]))
        for missing in one.get("missing", []):
            print(t("lo_missing", id=missing))
        if one.get("leaves_out"):
            print(t("lo_leaves_out", name=one["name"], ids=_join(one["leaves_out"])))
    if plan["not_suitable"]:
        print(t("lo_unsuit"))
        for row in plan["not_suitable"]:
            print(t("lo_skill", id=row.get("id", ""), why=row.get("why", "")))
    if plan["overlaps"]:
        print(t("lo_overlap"))
        for row in plan["overlaps"]:
            print(t("lo_skill", id=" / ".join(map(str, row.get("skills", []))), why=row.get("note", "")))


def _run(args: argparse.Namespace) -> tuple[object, int]:
    """Do what was asked; print the plain-language report unless --json. Returns (result, exit code)."""
    say = (lambda *a: None) if args.json else print
    if args.cmd == "search":
        r = search(args.words, args.limit)
        say(t("collections"))
        for c in r["collections"]:
            say(f"  {c['repo']}  {c['about']}\n    {c['url']}")
        if r["results"]:
            say(t("results"))
            for x in r["results"]:
                say(f"  {x['repo']}  ★{x['stars']}  {t('licence')}: {x['licence'] or t('no_licence_word')}  {x['updated']}\n"
                    f"    {x['about']}\n    {x['url']}")
        elif not r["note"] and args.words.strip():
            say(t("no_results"))
        if r["note"]:
            print(r["note"], file=sys.stderr)
        say(t("search_hint"))
        return r, 0
    if args.cmd == "list":
        r = list_skills(args.repo)
        say(t("list_head", repo=r["repo"], commit=r["commit"][:7] or "?", n=len(r["skills"]), licence=_licence_word(r["licence"])))
        for s in r["skills"]:  # names and paths come from the download: shown with control characters spelt out
            say(t("list_row", name=_visible(s["name"], 80), size=_mb(s["size"]), files=s["files"], path=_visible(s["path"], 160),
                  scripts=t("with_scripts", n=s["scripts"]) if s["scripts"] else ""))
            if s["description"]:
                say(f"      {_visible(s['description'], 150)}")
        say(t("list_hint", target=args.repo if " " not in args.repo else r["repo"]))
        return r, 0
    if args.cmd == "fetch":
        r = fetch_skills(args.repo, args.names, args.as_name or "")
        for s in r["fetched"]:
            say(t("fetched", name=s["name"], files=s["files"], size=_mb(s["size"]), repo=r["repo"], path=_visible(s["path"], 160),
                  licence=_licence_word(s["licence"])))
            if s["skipped"]:
                say(t("skipped", files=_join(s["skipped"])))
            say(t("fetch_hint", name=s["name"]))
        return r, 0
    if args.cmd == "vet":
        r = vet(args.name)
        if not args.json:
            _print_vet(r)
        return r, 0
    if args.cmd == "review":
        r = review(args.name, args.verdict, args.why, args.instead_of or "", args.for_stage)
        say(t("reviewed", name=r["name"], verdict=t("r_" + r["verdict"])))
        return r, 0
    if args.cmd == "install":
        r = install(args.name, args.scope, args.equip, args.yes)
        if not args.json:
            print(t("done_head" if r["installed"] else "plan_head", name=r["name"]))
            print(t("plan_move", src=r["from"], dst=r["to"], scope=t("scope_" + r["scope"])))
            if r["licence_note"] and r["scope"] == "project":
                print(t("licence_scope", what=t("lic_" + r["licence_note"])))
            print(t("plan_vet", verdict=t("v_" + r["verdict"])))
            if r["review"]:
                print(t("plan_review", verdict=t("r_" + r["review"]["verdict"]), why=r["review"]["why"]))
                if r["review"]["verdict"] in ("unfit", "duplicate"):
                    print(t("plan_warn"))
            else:
                print(t("plan_no_review"))
            print(t("equip_" + r["equip"], used=r["used"], slots=r["slots"]))
            if r["needs"]:
                print(t("deps_note", names=_join(r["needs"])))
            for note in r["notes"]:
                print(note)
            if not r["installed"]:
                flags = (" --scope personal" if r["scope"] == "personal" else "") + (" --equip" if args.equip else "")
                print(t("plan_yes", name=r["name"], flags=flags))
        return r, 0
    if args.cmd == "remove":
        r = remove(args.name, args.yes)
        if not args.json:
            print(t("rm_done" if r["removed"] else "rm_plan", name=r["name"]))
            print(t("rm_move", src=r["from"], dst=r["to"]) if r["present"] else t("rm_gone", src=r["from"]))
            if r["unequip"]:
                print(t("rm_unequip", id=r["id"]))
            for note in r["notes"]:
                print(note)
            if not r["removed"]:
                print(t("rm_yes", name=r["name"]))
        return r, 0
    if args.cmd == "overlaps":
        groups = overlaps()
        say(t("ov_head") if groups else t("ov_none"))
        for i, g in enumerate(groups, 1):
            say(t("ov_row", i=i, score=f"{g['score']:.2f}", shared=_join(g["shared"]) or "—", ids=_join(g["skills"])))
        return groups, 0
    if args.cmd == "loadout":
        if args.action == "save":
            if not args.file:
                raise SkillError(t("no_file", path="<file.json>"))
            path = Path(args.file)
            plan = save_loadout(path if path.is_absolute() else ROOT / path)
            say(t("lo_saved", n=len(plan["loadouts"])))
            shown = loadout() or plan  # as it is read back: with "leaves_out" for each set
            for one in shown["loadouts"]:
                if one.get("leaves_out"):
                    say(t("lo_leaves_out", name=one["name"], ids=_join(one["leaves_out"])))
            return shown, 0
        if args.action == "clear":
            say(t("lo_cleared") if _keep_previous() else t("lo_none"))
            return None, 0
        plan = loadout()
        if not args.json:
            print(t("lo_none")) if not plan else _print_loadout(plan)
        return plan, 0
    r = status()
    if not args.json:
        print(t("st_inbox", n=len(r["inbox"])) if r["inbox"] else t("st_inbox_none"))
        for s in r["inbox"]:
            checked = t("st_not_vetted") if not s["vet"] else t("st_stale") if s["vet"]["stale"] else t("v_" + s["vet"]["verdict"])
            judged = t("r_" + s["review"]["verdict"]) if s["review"] and not s["review"]["stale"] else t("st_no_review")
            print(t("st_row", name=s["name"], vet=checked, review=judged, repo=s["repo"] or "?"))
        print(t("st_installed", n=len(r["installed"])) if r["installed"] else t("st_installed_none"))
        for s in r["installed"]:
            print(t("st_irow", id=s["id"], scope=t("scope_" + s["scope"]), repo=s["repo"] or "?", vet=s["vet"],
                    equipped=(t("st_equipped") if s["equipped"] else "") + ("" if s["present"] else t("st_missing"))))
        print(t("st_loadout", n=len(r["loadout"]["names"]), made=r["loadout"]["made"]) if r["loadout"] else t("st_no_loadout"))
        print(t("st_slots", used=r["slots"]["used"], slots=r["slots"]["total"]))
    return r, 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # the messages may be Chinese; a Windows pipe is often not UTF-8
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print the result as JSON")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("search", parents=[common], help="repositories on GitHub that may hold skills (check with list)")
    p.add_argument("words")
    p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("list", parents=[common], help="the skills inside a repository")
    p.add_argument("repo", help="owner/repo[@ref] or a https://github.com/... link")
    p = sub.add_parser("fetch", parents=[common], help="copy skills into quarantine (resources/skills_inbox/)")
    p.add_argument("repo", help="owner/repo[@ref] or a https://github.com/... link")
    p.add_argument("names", nargs="*", help="skill names or paths (not needed when the link points at one skill)")
    p.add_argument("--as", dest="as_name", metavar="NAME", help="store it under another folder name")
    p = sub.add_parser("vet", parents=[common], help="machine check of a quarantined skill")
    p.add_argument("name")
    p = sub.add_parser("review", parents=[common], help="record the skill-scout's judgement")
    p.add_argument("name")
    p.add_argument("--verdict", required=True, choices=VERDICTS)
    p.add_argument("--why", required=True, help="one plain sentence")
    p.add_argument("--instead-of", metavar="ID", help="the installed skill that does the same job")
    p.add_argument("--for-stage", type=int, nargs="+", metavar="N", help="the stages (0-6) it helps with")
    p = sub.add_parser("install", parents=[common], help="install a checked skill (a preview without --yes)")
    p.add_argument("name")
    p.add_argument("--scope", choices=("project", "personal"), default="project")
    p.add_argument("--equip", action="store_true", help="also put it into the loadout (team.json) when a slot is free")
    p.add_argument("--yes", action="store_true", help="really install")
    p = sub.add_parser("remove", parents=[common], help="take out a skill this tool installed (a preview without --yes)")
    p.add_argument("name")
    p.add_argument("--yes", action="store_true", help="really remove")
    sub.add_parser("overlaps", parents=[common], help="installed skills that do the same job")
    p = sub.add_parser("loadout", parents=[common], help="the lead's recommended loadouts")
    p.add_argument("action", choices=("save", "show", "clear"))
    p.add_argument("file", nargs="?", help="for save: the JSON file with the loadouts")
    sub.add_parser("status", parents=[common], help="what is quarantined, installed and recommended")
    args = ap.parse_args(argv)
    try:
        result, code = _run(args)
    except PermissionError as e:
        message = t("busy", why=e.filename or type(e).__name__)
    except (ValueError, OSError) as e:  # expected problems: one plain sentence, no traceback
        message = str(e) or type(e).__name__
    else:
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    print(("错误：" if lang() == "zh" else "Error: ") + message, file=sys.stderr)
    if args.json:  # whoever reads the JSON gets an answer too
        print(json.dumps({"error": message}, ensure_ascii=False, indent=2))
    return 1


if __name__ == "__main__":
    sys.exit(main())
