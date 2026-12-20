#!/usr/bin/env python3
"""English for the dashboard.

The tools and the page are written in Chinese. This file holds the English wording:
  UI        text that the page itself draws (dashboard.html looks it up with t("中文"))
  EXACT     whole strings that the server sends (labels, notes, to-do items)
  PATTERNS  server strings with changing parts, as (regular expression, English template);
            {1}, {2} are the matched groups, themselves translated when they can be
  FRAGMENTS small pieces inside a device description

translate(obj) walks what the server is about to send and replaces every string it knows.
A string it does not know is left as it is, so text written by the user or by the team
(task names, the idea, results) is never touched.

    python tools/i18n.py        # list Chinese text in dashboard.html that has no English yet
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

CJK = re.compile(r"[\u4e00-\u9fff]")
# values under these keys are written by the user or the team, or are paths: never translated
SKIP_KEYS = {"content", "task", "result", "path", "target", "config", "models", "error"}

UI = {
    # page frame
    "研究团队面板": "Research Team Dashboard",
    "面板服务没有响应。请重新运行 <code>python tools/dashboard.py</code>（或双击\"启动面板.bat\"）。":
        "The dashboard server is not responding. Run <code>python tools/dashboard.py</code> again.",
    "面板页面": "Dashboard pages",
    "总览": "Overview", "阵容": "Line-up", "装备": "Skills", "装备#verb": "Equip", "设备": "Devices",
    "中文": "中文",
    # line-up page
    "组长": "Lead",
    "组长负责拆任务、调度队员、在关卡向你汇报。换组长会自动生成新组长需要的规则和配置文件，并删掉上一位组长的；研究进度和已有产出不受影响。正在进行的会话不会自己停下，请先结束它再换。":
        "The lead splits the work, sends out team members and reports to you at each gate. Choosing another lead writes the rule and settings files that lead needs and removes the previous lead's; progress and existing output are not affected. A session that is running does not stop by itself, so end it before you switch.",
    "外部审稿人": "Outside reviewers",
    "队员": "Team members",
    "队员由组长按阶段派出，这里只是列出来，暂时不能更换。":
        "The lead sends team members out stage by stage. They are listed here and cannot be changed yet.",
    "当前组长": "Current lead", "适配中": "In progress",
    "通过 {via}": "Via {via}",
    "正在探测…": "Checking…",
    "还不能当组长：这一家的适配还没有做。": "Cannot lead yet: support for this tool is not finished.",
    "怎么开始：": "How to start: ",
    "设为组长": "Make lead",
    "现在没有能用的独立审稿人：之后的产出不会经过跨模型审查。":
        "No independent reviewer is usable right now: output will not be reviewed by another model.",
    "现在只有 1 位能用的独立审稿人。按流程，结果要两个外部模型都审过才能在论文里称为定理。":
        "Only 1 independent reviewer is usable right now. Under the workflow, a result must be reviewed by two outside models before the paper may call it a theorem.",
    "现在有 {n} 位能用的独立审稿人。": "{n} independent reviewers are usable right now.",
    " 另有 {n} 位已启用但现在调用不了，对它的请求会写进 reviews/outbox/ 等你手动粘贴。":
        " Switched on but not callable right now: {n}. Requests to them are written to reviews/outbox/ for you to paste by hand.",
    " 和组长同一家的模型不算独立审查，会自动排除。":
        " A model from the lead's own family does not count as an independent reviewer and is left out.",
    "已停用": "Off", "和组长同一家": "Same family as lead", "现在调用不了": "Not callable now", "已启用": "On",
    "停用 ": "Switch off ", "启用 ": "Switch on ",
    "停用后，团队对它的调用会被直接拒绝，也不会生成手动粘贴的请求。":
        "While it is off, the team's calls to it are refused and no request file is written.",
    "模型": "Model", "自动（由 {via} 决定）": "Automatic ({via} decides)", "推理强度": "Reasoning effort",
    "正在读取…": "Loading…",
    # skills page
    "已装备": "Equipped",
    "组长在研究流程里只调用装备栏里的 skill。点背包里的\"装备\"，或把卡片拖到这里。改动在组长下一次开工时生效；这是写给组长的规则，目前没有技术上的拦截。":
        "In the workflow the lead only calls the skills equipped here. Click \"Equip\" in the bag, or drag a card here. A change applies the next time the lead starts work. This is a rule written for the lead; nothing enforces it technically yet.",
    "背包：这台电脑上已安装的 skill": "Bag: skills installed on this computer",
    "搜索名称或说明": "Search name or description", "搜索 skill": "Search skills",
    "当前组长是 {label}（{via}）：装备“个人”或“本项目”的 skill 时，会复制一份到项目的 .agents/skills/ 给它用；“插件”skill 依赖 Claude Code，它用不了。":
        "The current lead is {label} ({via}): an equipped \"Personal\" or \"This project\" skill is copied to the project's .agents/skills/ for it; \"Plugin\" skills depend on Claude Code and it cannot use them.",
    "{n} / {slots} 格": "{n} / {slots} slots",
    "（已满，先卸下一个才能再装）": " (full: take one off before adding another)",
    "空": "Empty", "卸下 ": "Take off ", "未安装": "Not installed",
    "全部": "All", "插件": "Plugins", "个人": "Personal", "本项目": "This project",
    "流程用到": "Used by the workflow", "不建议": "Not advised",
    "它是另一套完整流程，会和这里的阶段、关卡冲突":
        "It is a separate complete pipeline and conflicts with the stages and gates here",
    "。": ". ",
    "（没有说明）": "(no description)",
    "装备栏已满": "All slots are full", "卸下": "Take off",
    "没有符合条件的 skill。": "No skill matches.",
    # save points page
    "存档": "Save points", "实验运行": "Experiment runs", "项目存档": "Project save points",
    "每个实验会定时保存自己的状态。中断了不用从头再来：重跑同一条命令，或者对组长说\"接着跑\"，它会从最近一次保存继续。":
        "Every experiment saves its own state at intervals. After an interruption there is no need to start over: run the same command again, or tell the lead \"continue\", and it carries on from the latest save.",
    "给这份存档起个名字（可不填）": "Name this save point (optional)", "存档的名字": "Name of the save point",
    "现在存一份": "Save now",
    "组长在每个关卡汇报前、每次返工前会自动存一份。每份存档是 <code>.savepoints/</code> 里的一个 zip 文件，不含虚拟环境、下载的模型和数据、模型权重等大文件。恢复会改动很多文件，所以这里只给出命令：先运行它看会改什么，确认后在末尾加上 <code>--yes</code>；也可以直接对组长说\"回到某某存档\"。恢复前会自动把当前状态再存一份，并且不删除任何文件。":
        "The lead saves one before reporting at each gate and before each rework. Each save point is a zip file in <code>.savepoints/</code>, without large files such as the virtual environment, downloaded models and data, or model weights. Restoring changes many files, so only the command is given here: run it to see what would change, then add <code>--yes</code> at the end to go ahead; or simply tell the lead \"go back to save point X\". Before a restore the current state is saved again automatically, and no file is ever deleted.",
    "时间": "Time", "名字": "Name", "类型": "Kind", "当时的阶段": "Stage at the time", "大小": "Size", "回到这里": "Go back here",
    "还没有存档。点右上角的\"现在存一份\"，或者等团队到第一个关卡时自动生成。":
        "No save points yet. Click \"Save now\" at the top right, or wait for the team to make one at the first gate.",
    "已中断，可以接着跑": "Interrupted, can continue",
    "手动": "Manual", "关卡": "Gate", "返工前": "Before rework", "恢复前": "Before restore",
    "{done} / {n} 个已完成": "{done} / {n} done", "，{n} 个需要接着跑": ", to continue: {n}",
    "第 {n} 步": "step {n}", "已保存 {n} 次": "saves: {n}",
    "出错：": "Error: ", "接着跑：": "To continue: ",
    "还没有实验运行。阶段 3 开始跑实验后，这里会显示每个实验跑到哪一步。":
        "No experiment runs yet. Once experiments start in stage 3, this shows how far each one has got.",
    "{n} 个文件": "files: {n}",
    "已存档：{n} 个文件": "Saved: {n} files",
    "。有 {n} 个文件没有存进去（太大或被占用）：": ". Files left out (too large or in use): {n}: ", "、": ", ", "没有存档：": "Not saved: ",
    "没有存档：面板服务没有响应": "Not saved: the dashboard server is not responding",
    # devices page
    "算力设备": "Compute devices", "重新探测": "Scan again",
    "实验方案只会用到已启用的设备。停用 GPU 后，团队会把实验规模控制在其余设备能跑的范围内。":
        "Experiment plans only use the devices that are on. With the GPU off, the team keeps experiments small enough for the remaining devices.",
    "不可用": "Unavailable", "云端": "Cloud", "本机": "This computer",
    "项目所在磁盘剩余 {n} GB": "{n} GB free on the project's disk",
    "探测于 ": "Scanned ",
    # overview page
    "开始之前": "Before you start", "需要你处理": "Needs you",
    "研究进度": "Progress", "团队成员": "Team",
    "任务记录（最近 30 条）": "Task log (latest 30)",
    "开始": "Started", "成员": "Member", "任务": "Task", "状态": "Status", "用时": "Time",
    "还没有任务记录。团队开始工作后，这里会列出每个子 agent、ARS 和外部审稿人的任务。":
        "No tasks yet. Once the team starts, each subagent, ARS and outside-reviewer task is listed here.",
    "最近改动的文件": "Recently changed files",
    "我的想法": "My idea",
    "放弃修改": "Discard changes", "保存 (Ctrl+S)": "Save (Ctrl+S)",
    "这个文件刚刚在磁盘上被改过（可能是 Claude 或你在别处改的），和你这里的修改冲突。":
        "This file was just changed on disk (by the lead, or by you elsewhere), which conflicts with your edits here.",
    "用磁盘上的版本": "Use the version on disk", "保留我的并覆盖": "Keep mine and overwrite",
    "idea.md 的内容": "Contents of idea.md",
    "保存后直接写入文件，团队下次读取时就是新内容。研究已经开始后再改想法，请在 Claude 里说一声\"我改了 idea\"，否则已完成的阶段不会自动重做。":
        "Saving writes straight to the file, and the team reads the new text next time. If you change the idea after research has started, tell the lead \"I changed the idea\"; finished stages are not redone automatically.",
    "运行中": "Running", "已完成": "Done", "失败": "Failed", "可能已中断": "May have stopped",
    "需手动粘贴": "Paste by hand", "空闲": "Idle",
    "工作中": "Working", "等队员完成": "Waiting for the team", "等你的指示": "Waiting for you",
    "还没有记录": "Nothing recorded yet",
    "进行中": "In progress", "等你决定": "Your decision", "返工中": "Reworking", "未开始": "Not started",
    "读取": "Read", "写入": "Write", "修改": "Edit", "运行": "Run", "搜索": "Search", "查找文件": "Find files",
    "网上搜索": "Web search", "读网页": "Read web page", "派任务": "Assign task", "调用 skill": "Call skill",
    "提交结果": "Hand back result",
    "使用{name}工具": "Use {name} tool",
    "{n} 秒": "{n} s", "{m} 分 {s} 秒": "{m} min {s} s", "{h} 小时 {m} 分": "{h} h {m} min",
    "刚刚": "just now", "{n} 秒前": "{n} s ago", "{n} 分钟前": "{n} min ago", "{n} 小时前": "{n} h ago",
    "{n} 天前": "{n} d ago",
    "最近一次活动：": "Last activity: ",
    "还没有收到活动记录（团队开始工作后才会有；新加的记录功能需要新开一个 Claude 会话才生效）":
        "No activity recorded yet (it appears once the team starts; recording only takes effect in a new session with the lead)",
    "当前：": "Now: ",
    "阶段 {n}": "Stage {n}", "之后是{gate}": "Then {gate}",
    "读不到 STATUS.md 里的阶段表。": "Cannot read the stage table in STATUS.md.",
    "这个状态已持续 {t}": "In this state for {t}",
    "最近动作：": "Last action: ",
    "运行中 × {n}": "Running × {n}",
    "已用 {t}": "{t} so far",
    "上一个任务：": "Previous task: ",
    " · 已完成 {n} 个任务": " · tasks done: {n}",
    "任务：": "Task: ", "结果：": "Result: ",
    "还没有文件。": "No files yet.",
    "有未保存的修改": "Unsaved changes", "已保存，和文件一致": "Saved, same as the file",
    "文件在磁盘上有更新，已同步到这里": "The file changed on disk and was reloaded here",
    "正在保存…": "Saving…",
    "没有保存：文件在磁盘上被改过": "Not saved: the file was changed on disk",
    "保存失败：": "Save failed: ", "已保存 ": "Saved ",
    "放弃这里未保存的修改，重新读取文件？": "Discard the unsaved changes here and reload the file?",
    "已重新读取文件": "File reloaded", "已换成磁盘上的版本": "Replaced with the version on disk",
    "读不到 idea.md": "Cannot read idea.md",
    "好了": "Ready", "要处理": "To do", "可选": "Optional",
    "必需的都好了，下面是可选项": "Everything required is ready; the rest is optional",
    "还有 {n} 项要处理": "Still to do: {n}",
    "探测失败：面板服务没有响应": "Scan failed: the dashboard server is not responding",
    "组长已切换，但生成文件时出错：": "The lead was switched, but writing its files failed: ",
    "已切换：写入 {w} 个文件，删除 {r} 个。": "Switched: {w} files written, {r} removed. ",
    "没有保存：": "Not saved: ", "组长已切换": "Lead switched",
    "已保存到 team.json，组长下次开工时生效": "Saved to team.json; applies the next time the lead starts work",
    "没有保存：面板服务没有响应": "Not saved: the dashboard server is not responding",
    "界面已切换为中文；组长下次开工时也用中文和你交流": "界面已切换为中文；组长下次开工时也用中文和你交流",
    "界面已切换为英文；组长下次开工时也用英文和你交流":
        "Switched to English; the lead will also talk to you in English the next time it starts work",
}

EXACT = {
    # team members
    "文献调研员": "Literature scout", "研究员": "Researcher", "写手": "Writer",
    "GPT 审稿人": "GPT reviewer", "Gemini 审稿人": "Gemini reviewer", "Claude 审稿人": "Claude reviewer",
    "ARS 插件": "ARS plugin", "其他子 agent": "Other subagent",
    "调度、整合、在关卡向你汇报": "Plans, combines the work, reports to you at gates",
    "查论文、代码、数据集，判断新颖性": "Finds papers, code and datasets; judges novelty",
    "理论证明和实验": "Proofs and experiments",
    "写论文、改论文": "Writes and revises the paper",
    "外部独立审查（Codex）": "Independent outside review (Codex)",
    "外部独立审查（Antigravity）": "Independent outside review (Antigravity)",
    "外部独立审查（Claude Code）": "Independent outside review (Claude Code)",
    "文献综述、筛选、核查、模拟审稿": "Literature review, screening, fact-checking, mock peer review",
    "Claude Code 命令行": "Claude Code CLI",
    "（没有任务说明）": "(no task description)", "（没有记录到任务说明）": "(task description not recorded)",
    "需要你看一下 Claude 窗口": "Please look at the Claude window",
    # stages as written in STATUS.md
    "澄清想法": "Clarify the idea", "文献与新颖性": "Literature and novelty",
    "理论建模 + 实验方案": "Theory + experiment plan", "实验": "Experiments", "写作": "Writing",
    "审稿与修改": "Review and revision", "定稿": "Final version",
    "未开始": "Not started", "进行中": "In progress", "等待用户": "Waiting for you", "返工中": "Reworking", "完成": "Done",
    "尚未开始——等待用户在 00_idea/idea.md 写下想法后运行 /kickoff。":
        "Not started: write your idea in 00_idea/idea.md, then run /kickoff.",
    # to-do items
    "先在下方写下你的想法并保存，然后在 Claude 里输入 /kickoff":
        "Write your idea below and save it, then type /kickoff to the lead",
    "两位外部审稿人都已停用：之后的产出不会经过跨模型审查（可在“阵容”页重新启用）":
        "No independent outside reviewer is on: output will not be reviewed by another model (switch one on in Line-up)",
    # how to start each lead
    "在 Claude 桌面版或 Claude Code 里打开这个项目文件夹，输入 /kickoff。":
        "Open this project folder in the Claude desktop app or Claude Code and type /kickoff.",
    "在项目文件夹里打开终端运行 codex。第一次要信任这个项目，并输入 /hooks 审核、信任面板的记录钩子；然后输入 $kickoff。":
        "Open a terminal in the project folder and run codex. The first time, trust the project and type /hooks to review and trust the dashboard's recording hooks; then type $kickoff.",
    "在项目文件夹里打开终端运行 agy。第一次要信任这个文件夹，面板的记录钩子和自定义队员才会加载；然后输入 /kickoff。":
        "Open a terminal in the project folder and run agy. The first time, trust the folder so the dashboard's recording hooks and the custom team members load; then type /kickoff.",
    # what is installed
    "未安装": "Not installed", "已登录": "Signed in", "可用": "Available", "未检测到": "Not found",
    "已安装，未登录（在终端运行 codex 登录）": "Installed, not signed in (run codex in a terminal to sign in)",
    "已安装，未登录（在终端运行 agy 登录）": "Installed, not signed in (run agy in a terminal to sign in)",
    "已安装命令行版": "Command-line version installed",
    "没有安装命令行版（当组长用桌面版就够；当审稿人需要命令行版）":
        "Command-line version not installed (the desktop app is enough to lead; reviewing needs the command line)",
    "已安装，没有设置 API key": "Installed, no API key set",
    "这个 Python 环境里没有装 PyTorch": "PyTorch is not installed in this Python environment",
    "本机 CPU": "Local CPU",
    "免费或订阅的云端 GPU": "Cloud GPU, free or by subscription",
    "手动：团队把实验整理成 notebook，由你上传到 Colab 运行，再把结果放回项目。":
        "By hand: the team prepares a notebook, you upload and run it on Colab and put the results back in the project.",
    "按用量付费的云端 GPU": "Cloud GPU, paid by use",
    "会产生费用：即使启用，每次提交任务前组长仍会先问你。":
        "Costs money: even when on, the lead asks you before every job it submits.",
    "没有找到 Hugging Face 登录信息（先运行 hf auth login）。":
        "No Hugging Face sign-in found (run hf auth login first).",
    "本项目": "This project", "个人": "Personal",
    # first-run checklist
    "需要 Python 3.10 或更新的版本。": "Python 3.10 or newer is needed.",
    "已经连上面板（收到过它的活动记录）": "Connected to the dashboard (activity from it has been recorded)",
    "组长：Claude": "Lead: Claude",
    "还没有收到过 Claude 的活动记录": "No activity from Claude recorded yet",
    "安装 Claude Code（桌面版或命令行版），用它打开这个项目文件夹，然后说一句话试试。":
        "Install Claude Code (desktop app or command line), open this project folder with it, and say something to try it.",
    "跨模型审查": "Cross-model review",
    "没有一位能自动调用的独立审稿人": "No independent reviewer can be called automatically",
    "至少装好并登录一位审稿人的命令行工具，或者接受每次手动粘贴审稿请求。":
        "Install and sign in to at least one reviewer's command-line tool, or accept pasting each review request by hand.",
    "没有安装": "Not installed",
    "可选：在 Claude Code 里安装 academic-research-skills 插件后，文献综述、筛选、核查、模拟审稿这些步骤才会用上它；没有时组长会跳过并注明。":
        "Optional: with the academic-research-skills plugin installed in Claude Code, the literature review, screening, fact-checking and mock review steps use it; without it the lead skips them and says so.",
    "算力": "Compute",
    "没有检测到 NVIDIA GPU，实验只能用 CPU 或云端": "No NVIDIA GPU found; experiments can only use the CPU or the cloud",
    "可选：需要 GPU 的实验可以在“设备”页启用 Colab，由你上传 notebook 运行。":
        "Optional: for experiments that need a GPU, switch on Colab in Devices and run the notebook yourself.",
    "研究想法": "Research idea",
    "00_idea/idea.md 还是空的": "00_idea/idea.md is still empty", "已填写": "Filled in",
    "在本页下方“我的想法”里写下想法并保存。": "Write your idea under \"My idea\" below and save it.",
    # notes from switching the lead
    "CLAUDE.md 太长，放不进 Codex 的 32 KiB 规则上限，AGENTS.md 里改成了“开工前先读 CLAUDE.md”。这比直接内嵌弱一些：规则是否被读到取决于模型是否照做。":
        "CLAUDE.md is too long for Codex's 32 KiB rule limit, so AGENTS.md now says \"read CLAUDE.md before starting\". That is weaker than including the rules: whether they are read depends on the model doing so.",
    "CLAUDE.md 太长，AGENTS.md 里改成了“开工前先读 CLAUDE.md”。规则是否被读到取决于模型是否照做。":
        "CLAUDE.md is too long, so AGENTS.md now says \"read CLAUDE.md before starting\". Whether the rules are read depends on the model doing so.",
    "启动方式：在项目文件夹里打开终端运行 codex。第一次需要信任这个项目，并输入 /hooks 审核、信任面板的记录钩子（不信任也能工作，只是面板看不到活动）。然后输入 $kickoff。":
        "To start: open a terminal in the project folder and run codex. The first time, trust the project and type /hooks to review and trust the dashboard's recording hooks (it works without that, but the dashboard sees no activity). Then type $kickoff.",
    "启动方式：在项目文件夹里打开终端运行 agy。第一次要信任这个文件夹，面板的记录钩子和自定义队员才会加载；然后输入 /kickoff。":
        "To start: open a terminal in the project folder and run agy. The first time, trust the folder so the dashboard's recording hooks and the custom team members load; then type /kickoff.",
    "内容为空或超过 1 MB": "Empty, or larger than 1 MB",
}

PATTERNS = [(re.compile(p, re.S), t) for p, t in [
    (r"组长（(.+)）", "Lead ({1})"),
    (r"恢复 (.+) 之前", "Before restoring {1}"),
    (r"组长：(.+)", "Lead: {1}"),
    (r"讨论：(.*)", "Discussion: {1}"),
    (r"独立推导：(.*)", "Independent derivation: {1}"),
    (r"(\w*) 审查：(.*)", "{1} review: {2}"),
    (r"Claude 窗口需要你处理：(.*)", "The Claude window needs you: {1}"),
    (r"关卡等你决定：阶段 (\d) (.+)。在 Claude 里回复 /next 或写下返工意见。",
     "A gate is waiting for your decision: stage {1}, {2}. Reply /next to the lead, or say what to redo."),
    (r"有 (\d+) 项下载等你批准（resources/DOWNLOAD_LIST.md）",
     "Downloads waiting for your approval: {1} (resources/DOWNLOAD_LIST.md)"),
    (r"可选：把 reviews/outbox/(.+) 粘贴到 Gemini 桌面版做加强审查",
     "Optional: paste reviews/outbox/{1} into the Gemini desktop app for a stronger review"),
    (r"关卡 (\d)", "gate {1}"),
    (r"(.+)；还没有收到过它的活动记录", "{1}; no activity from it recorded yet"),
    (r"安装并登录 (.+) 后，它可以自动审稿。没有它时，审稿请求会写进 reviews/outbox/，由你手动粘贴到对应的应用。",
     "With {1} installed and signed in, it reviews automatically. Without it, review requests are written to reviews/outbox/ for you to paste into its app."),
    (r"已安装，(\d+) 个 skill", "Installed, skills: {1}"),
    (r"已登录，可用 (\d+) 个 Gemini 模型", "Signed in, Gemini models available: {1}"),
    (r"这个 Python 环境里的 PyTorch（(.+)）是 CPU 版，用不了 GPU；跑 GPU 实验前要换成 CUDA 版",
     "The PyTorch in this Python environment ({1}) is the CPU build and cannot use the GPU; install the CUDA build before running GPU experiments"),
    (r"本机 GPU (\d+)", "Local GPU {1}"),
    (r"插件 (.+)", "Plugin {1}"),
    (r"装备栏里这些 skill 没法交给新组长（Claude 插件 skill 依赖 Claude Code，或者这台电脑上没装）：(.+)。其中 ARS 的步骤改由组长直接完成。",
     "These equipped skills cannot be handed to the new lead (Claude plugin skills depend on Claude Code, or the skill is not installed here): {1}. The lead does the ARS steps itself instead."),
    (r"skill (.+) 有 (\d+) MB，太大，没有复制。", "Skill {1} is {2} MB, too large, and was not copied."),
    (r"这些文件已经存在、而且不是本脚本生成的，没有覆盖：(.+)。想用生成的版本，请先把它们移走。",
     "These files already exist and were not generated by this tool, so they were left alone: {1}. Move them away first if you want the generated versions."),
    (r"不认识的组长：(.+)", "Unknown lead: {1}"),
    (r"语言只能是 zh 或 en：(.+)", "The language must be zh or en: {1}"),
]]

FRAGMENTS = [(re.compile(p), t) for p, t in [
    (r"(\d+|\?) 线程", r"\1 threads"), (r"内存 (\d+) GB", r"\1 GB RAM"), (r"显存 (\d+) GB", r"\1 GB VRAM"),
]]


def text(s: str, key: str = "") -> str:
    """The English for one server string, or the string itself when it is not one we wrote."""
    if not CJK.search(s):
        return s
    if s in EXACT:
        return EXACT[s]
    for pattern, template in PATTERNS:
        m = pattern.fullmatch(s)
        if m:
            return re.sub(r"\{(\d)\}", lambda g: text(m.group(int(g.group(1)))), template)
    if key == "detail":
        for pattern, template in FRAGMENTS:
            s = pattern.sub(template, s)
    return s


def translate(obj, key: str = ""):
    """Translate every string we know inside a JSON-like value."""
    if isinstance(obj, str):
        return text(obj, key)
    if isinstance(obj, list):
        return [translate(v, key) for v in obj]
    if isinstance(obj, dict):
        return {k: v if k in SKIP_KEYS else translate(v, k) for k, v in obj.items()}
    return obj


def page_keys(html: str) -> set[str]:
    """Every piece of Chinese text in dashboard.html: marked elements, marked attributes, strings in the script."""
    body, _, script = html.partition("<script>")
    keys = {k.strip() for k in re.findall(
        r'<[^>]*\bdata-t(?=[\s>])[^>]*>(.*?)</(?:h1|h2|p|span|button|div|th|title)>', body, re.S)}
    keys |= set(re.findall(r'data-t-(?:placeholder|label)="([^"]*)"', body))
    keys |= set(re.findall(r'"([^"\n]*[\u4e00-\u9fff][^"\n]*)"', script))
    return {k for k in keys if CJK.search(k)}


def unmarked(html: str) -> list[str]:
    """Lines of the page's markup with Chinese text that is not marked for translation."""
    body = html.partition("</style>")[2].partition("<script>")[0]
    body = re.sub(r'<[^>]*\bdata-t(?=[\s>])[^>]*>.*?</(?:h1|h2|p|span|button|div|th|title)>', "", body, flags=re.S)
    body = re.sub(r'data-t-\w+="[^"]*"', "", body)
    return [line.strip() for line in body.splitlines() if CJK.search(line)]


def missing() -> list[str]:
    html = (Path(__file__).resolve().parent / "dashboard.html").read_text(encoding="utf-8")
    return sorted(page_keys(html) - set(UI)) + unmarked(html)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    gaps = missing()
    print("\n".join(gaps) if gaps else "Every piece of text in dashboard.html has English.")
    sys.exit(1 if gaps else 0)
