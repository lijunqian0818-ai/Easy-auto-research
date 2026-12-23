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
    "中文": "中文", "切换到中文": "切换到中文",
    # sidebar, page headers and the home page
    "研究": "Research", "设置": "Settings", "主页": "Home", "任务记录": "Activity",
    "研究走到了哪一步、什么在等你，一眼看清。": "Where the research stands and what is waiting for you, at a glance.",
    "组长用大白话写的研究现状：结论、思路、阶段性成果、风险和用量。":
        "The lead's plain account of the research: the verdict, the path taken, results so far, risks and usage.",
    "你的原话，以及组长据此整理的研究问题和目标结果。":
        "Your own words, and the research question and target results the lead drew from them.",
    "团队最近做过的任务和改动过的文件。": "What the team has worked on lately, and the files it changed.",
    "选组长、外部审稿人，以及实验代码用的编程语言。":
        "Choose the lead, the outside reviewers and the programming language of the experiment code.",
    "组长在研究流程里可以调用的 skill。": "The skills the lead may call in the workflow.",
    "实验可以用哪些算力。": "Which compute the experiments may use.",
    "实验运行到了哪一步，以及整个项目的存档。": "How far each experiment run has got, and snapshots of the whole project.",
    "团队需要你的时候，怎么提醒你。": "How you are told when the team needs you.",
    "当前阶段": "Current stage", "完成的阶段": "Stages done", "等你处理": "Waiting for you", "团队": "Team",
    "{n} 个在工作": "{n} working", "都空闲": "All idle",
    "全部完成": "All done", "还有 {n} 个阶段": "{n} stages to go",
    "见下面的“需要你处理”": "See \"Needs you\" below", "现在没有要你做的事": "Nothing needs you right now",
    "看任务记录 →": "See activity →",
    # the experiments' main programming language (line-up page)
    "主要编程语言": "Main coding language",
    "团队用这种语言写这个项目的实验代码（experiments/src）。工作流自己的工具（tools/ 里的脚本）一直是 Python，不受影响。改动在组长下一次开工时生效。":
        "The team writes this project's experiment code (experiments/src) in this language. The workflow's own tools (the scripts in tools/) stay Python either way. A change applies the next time the lead starts work.",
    "已保存：实验代码的主要语言是 {lang}，组长下次开工时生效":
        "Saved: the experiment code's main language is {lang}; this applies the next time the lead starts work",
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
    "保留我的并覆盖": "Keep mine and overwrite",
    "idea.md 的内容": "Contents of idea.md",
    # the idea card: three versions of the idea, and the conflict box
    "想法的三个版本": "Three versions of the idea",
    "我的原话": "My own words", "组长整理的研究问题": "Research question by the lead", "目标结果": "Target results",
    "组长已经把你的想法整理成了研究问题（比这里的原话新），在第二个标签“组长整理的研究问题”里。这里仍然是你自己的原话。":
        "The lead has turned your idea into a research question (newer than your words here); it is in the second tab, \"Research question by the lead\". This tab still holds your own words.",
    "去看看": "Show me",
    "组长根据你的原话整理出的研究问题、核心假设和预期贡献。这里只能看；想改，直接在 Claude 里告诉组长。":
        "The research question, core assumptions and expected contributions the lead wrote from your words. Read only here; to change it, tell the lead.",
    "论文想得出的每一条结论、对应的图表、要多强的证据才算成立。这里只能看；想改，直接在 Claude 里告诉组长。":
        "Each conclusion the paper aims for, the figure or table that shows it, and how strong the evidence must be. Read only here; to change it, tell the lead.",
    "组长还没有写这个文件。阶段 0（澄清想法）结束时会有，到时这里会自动出现。":
        "The lead has not written this file yet. It comes at the end of stage 0 (Clarify the idea) and will appear here by itself.",
    "更新于 {when}": "Updated {when}",
    "“{what}”有新版本，你还没看过。": "There is a new version of \"{what}\" that you have not looked at yet.",
    "看看新版本": "Look at the new version", "换成新版本": "Use the new version",
    "磁盘上的新版本（只读，你的修改还在上面的框里）：": "The new version on disk (read only; your edits are still in the box above):",
    "idea.md 在 {time} 被改过（可能是组长改的），你这里还有没保存的修改。":
        "idea.md was changed at {time} (probably by the lead), and you have unsaved edits here.",
    "idea.md 在 {time} 被改过（可能是组长改的），你这里还有没保存的修改。你的修改还在框里，选一个处理办法：":
        "idea.md was changed at {time} (probably by the lead), and you have unsaved edits here. Your edits are still in the box. Choose what to do:",
    "idea.md 在磁盘上被改过，你这里还有没保存的修改：请到“我的想法”里选择怎么处理。":
        "idea.md was changed on disk while you have unsaved edits: choose what to do under \"My idea\".",
    "去处理": "Deal with it",
    "磁盘上有新版本，你的修改还没保存": "A newer version is on disk; your edits are not saved",
    "保存失败：面板服务没有响应": "Save failed: the dashboard server is not responding",
    "已换成新版本": "Switched to the new version",
    "已换成新版本；你的草稿留在这个浏览器里，点“找回我的草稿”就能拿回来。":
        "Switched to the new version. Your draft is kept in this browser; click \"Bring back my draft\" to get it back.",
    "这个浏览器存不下你的草稿。仍然换成新版本、丢掉你的修改吗？":
        "This browser cannot keep your draft. Use the new version anyway and lose your edits?",
    "你在 {time} 没保存的草稿还留在这个浏览器里。": "Your unsaved draft from {time} is kept in this browser.",
    "找回我的草稿": "Bring back my draft", "不要了": "Throw it away",
    "用草稿替换框里现在没保存的内容？": "Replace the unsaved text in the box with the draft?",
    "草稿已放回框里，还没保存": "Draft put back in the box, not saved yet",
    "把这份草稿丢掉？丢掉后找不回来。": "Throw this draft away? It cannot be brought back.",
    # read-only file viewer
    "查看文件": "View file", "关闭": "Close",
    "这张图片显示不了（可能太大、不存在或不允许查看）。": "This picture cannot be shown (it may be too large, missing, or not allowed).",
    "文件很大，这里只显示前 400 KB。": "The file is large; only the first 400 KB is shown.",
    "读不到这个文件：面板服务没有响应": "Cannot read this file: the dashboard server is not responding",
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
    "已重新读取文件": "File reloaded",
    "暂时读不到 idea.md，会自动再试": "Cannot read idea.md just now; trying again automatically",
    "现在读不到 idea.md，请过一会儿再点一次": "Cannot read idea.md just now; please click again in a moment",
    "（还有 {n} 份更早的草稿，找回这份之后会接着显示。）": " ({n} older drafts are kept too; each shows up here after you bring this one back.)",
    # when the server answers with an error, or not at all
    "面板服务没有响应。": "The dashboard server is not responding.",
    "面板读取数据时出了错，几秒后会自动再试。": "The dashboard ran into an error while reading its data. It will try again in a few seconds.",
    "读不到成果板：面板服务没有响应。": "Cannot read the results board: the dashboard server is not responding.",
    "读不到推荐搭配，过几秒会自动再试。": "Cannot read the recommended loadouts; trying again in a few seconds.",
    "正在探测这台电脑上的 skill 和设备…": "Looking for the skills and devices on this computer…",
    "探测这台电脑时出了错，过一会儿会自动再试。": "Looking at this computer failed; it will try again in a moment.",
    "探测失败：": "Scan failed: ",
    "好了": "Ready", "要处理": "To do", "可选": "Optional",
    "必需的都好了，下面是可选项": "Everything required is ready; the rest is optional",
    "还有 {n} 项要处理": "Still to do: {n}",
    "探测失败：面板服务没有响应": "Scan failed: the dashboard server is not responding",
    "组长已切换，但生成文件时出错：": "The lead was switched, but writing its files failed: ",
    "已切换：写入 {w} 个文件，删除 {r} 个。": "Switched: {w} files written, {r} removed. ",
    "没有保存：": "Not saved: ", "组长已切换": "Lead switched",
    "已保存到 team.json，组长下次开工时生效": "Saved to team.json; applies the next time the lead starts work",
    "没有保存：面板服务没有响应": "Not saved: the dashboard server is not responding",
    # results page
    "成果": "Results", "现在的结论": "Where we stand", "看完整成果 →": "See all results →",
    "成果板还是空的": "The results board is still empty",
    "这一页会用大白话讲清楚研究走到了哪一步：现在的结论和建议、从想法到结果的思路、每个阶段拿到了什么、有哪些风险，以及到目前为止花了多少。":
        "This page tells you in plain words where the research stands: the current conclusion and advice, the line of thinking from idea to result, what each stage has produced, the risks, and what has been used so far.",
    "它由组长来写：每到一个关卡（第一次通常是阶段 0“澄清想法”结束时），组长都会更新它。在那之前，下面只显示用量。":
        "The lead writes it and updates it at every gate (the first time is usually at the end of stage 0, \"Clarify the idea\"). Until then, only the usage is shown below.",
    "思路": "Line of thinking",
    "从想法走到结果的几步：✓ 做完了，● 正在做，○ 还没做；划掉的是放弃了的步骤。":
        "The steps from the idea to the result: ✓ done, ● in progress, ○ still to do; struck-through steps were given up.",
    "阶段性成果": "Results by stage",
    "每个阶段拿到了什么。点文件名可以直接在这里打开看（只读）。":
        "What each stage has produced. Click a file name to open it here (read only).",
    "风险": "Risks", "已经花了多少": "What has been used so far",
    "阶段": "Stage", "模型请求": "Model requests", "新读入": "New input", "重复读取的上下文": "Context read again",
    "模型写出": "Written by models", "子任务": "Subagent tasks", "审稿": "Reviews", "实验小时": "Experiment hours",
    "“新读入”“重复读取的上下文”“模型写出”都是 token 数（模型读写文字的计量单位）。这里只有次数和数量，不是账单。":
        "\"New input\", \"Context read again\" and \"Written by models\" are token counts (the unit in which models count text). These are counts only, not a bill.",
    "走不通的路": "Paths that did not work",
    "放弃了的做法和撤回的成果都留在这里，不删除：不利的结果也是研究的一部分。":
        "Approaches that were given up and results that were withdrawn stay here and are never deleted: results that went against us are part of the research too.",
    "建议继续": "Keep going", "谨慎推进": "Go ahead with care", "不建议继续": "Not advised to continue", "还没有判断": "No judgement yet",
    "高": "High", "中": "Medium", "低": "Low", "还不清楚": "Not clear yet",
    "高风险": "High risk", "中风险": "Medium risk", "低风险": "Low risk",
    "正在尝试": "Trying", "行得通": "Works", "暂停了": "Paused", "放弃了": "Given up",
    "做完了": "Done", "正在做": "In progress", "还没做": "To do",
    "组长还没有写一句话总结。": "The lead has not written a one-sentence summary yet.",
    "建议": "Advice", "可行性": "Feasibility",
    "这是阶段 {n} 时的判断": "Judged at stage {n}",
    "下一步：": "Next: ", "需要你做的：": "What you need to do: ",
    "我们在这里": "We are here",
    "做法：": "What we try: ", "为什么放弃：": "Why it was given up: ", "（没有写原因）": "(no reason given)",
    "依据：": "Evidence: ", "已被替代": "Replaced", "已撤回": "Withdrawn", "原因：": "Reason: ",
    "换成了：{title}": "Replaced by: {title}", "来自做法：{title}": "From the approach: {title}",
    "这个阶段还没有成果。": "Nothing from this stage yet.",
    "怎么应对：": "What we do about it: ", "组长没有列出风险。": "The lead has not listed any risks.",
    "刚刚更新": "Just updated",
    "BOARD.json 坏了，读不出来；组长下次写入时会先留一份备份再重新开始。":
        "BOARD.json is damaged and cannot be read; the next time the lead writes it, a backup is kept first and a new board is started.",
    "BOARD.json 暂时读不了（可能正被别的程序占用），这里显示的是上一次读到的内容。":
        "BOARD.json cannot be read just now (another program may be using it); this shows what was read last time.",
    "成果板可能过期：": "The results board may be out of date: ",
    "成果板更新于 {when}": "Updated {when}",
    "正在用的做法": "Approaches in use", "组长还没有写思路。": "The lead has not written the line of thinking yet.",
    "正在统计…": "Counting…", "统计于 {when}": "Counted {when}", "还没有统计到用量。": "No usage counted yet.", "合计": "Total",
    # skills page: loadouts, look-alikes, quarantine
    "推荐搭配": "Recommended loadouts",
    "和这些功能相近：": "Does nearly the same job as: ", "功能相近": "Similar",
    "{n} 个还没安装": "{n} not installed yet", "{n} 个还没装备": "{n} not equipped yet", "，": ", ",
    "正在用": "In use", "都已安装并装备": "All installed and equipped", "用这套搭配": "Use this loadout",
    "不适合这个想法的 skill（{n}）": "Skills that do not suit this idea ({n})",
    "为“{what}”推荐": "Recommended for \"{what}\"", "推荐于 {when}": "made {when}",
    "还没有推荐搭配。想要的话，在 Claude 里对组长说“帮我配一套技能”（或输入 /loadout），它会按你的想法推荐几套。":
        "No recommended loadout yet. If you want one, tell the lead \"put together a set of skills for me\" (or type /loadout), and it will recommend a few for your idea.",
    "换上“{name}”这套搭配吗？会从装备栏卸下：{list}。": "Switch to the loadout \"{name}\"? These will be taken off the skill bar: {list}.",
    "换上“{name}”这套搭配吗？装备栏里现在的 skill 都会留着。": "Switch to the loadout \"{name}\"? Every skill equipped now stays.",
    "其中 {list} 是研究流程要用的：卸下后，组长会跳过用到它们的步骤。":
        "{list}: the research workflow uses these, and without them the lead skips the steps that need them.",
    "研究流程要用的 {list} 会留在装备栏里。": "{list}: the research workflow uses these, so they stay equipped.",
    "已换成“{name}”这套搭配": "Switched to the loadout \"{name}\"",
    "；其中 {n} 个还没安装，没有放进装备栏": "; not installed yet, so left out: {n}",
    "待你决定的新技能": "New skills waiting for your decision",
    "这些 skill 是从网上下载来的，先放在隔离区 <code>resources/skills_inbox/</code> 里，还没有安装。它们是别人写的说明和代码，所以这里没有安装按钮：看完检查结果和技能管家的判断后，想装就在 Claude 里对组长说“装上它”并说出名字；不想要就说“不要它”。":
        "These skills were downloaded from the web and wait in quarantine in <code>resources/skills_inbox/</code>; they are not installed. They are instructions and code written by other people, so there is no install button here: after reading the check and the skill scout's judgement, tell the lead \"install it\" with its name if you want it, or \"I don't want it\".",
    "{n} 个": "{n}",
    "来源：": "Source: ", "不清楚": "unknown", "许可证：": "Licence: ",
    "没有许可证": "no licence", "看不出是哪种许可证": "licence of an unknown kind",
    "机器检查": "Machine check", "通过": "Passed", "要留意": "Look carefully", "已拦下": "Blocked", "还没检查": "Not checked yet",
    "检查之后内容变过，要重新检查": "Changed since the check; needs checking again",
    "技能管家": "Skill scout", "适合": "Fits", "部分适合": "Partly fits", "不适合": "Does not fit", "重复": "Duplicate",
    "还没判断": "Not judged yet", "可以代替：{id}": "Could replace: {id}", "用在阶段：{list}": "For stages: {list}",
    # notifications page
    "通知": "Notifications", "这个项目的提醒": "Notifications for this project",
    "团队自己干活时，一到需要你的时候（关卡等你决定、等你批准、实验跑完或出错），就在这台电脑上弹通知，也可以发到你的手机上。下面这些开关只对这个项目有效，保存在 team.json 里。":
        "While the team works on its own, you get a notice on this computer, and on your phone if you like, as soon as it needs you (a gate waiting for your decision, an approval, an experiment that finished or failed). These switches apply to this project only and are saved in team.json.",
    "提醒哪些事": "What to tell you about",
    "消息里的项目名": "Project name in messages", "不填时用“研究项目”": "Empty means \"Research project\"", "保存名字": "Save name",
    "消息里只会有这个名字、阶段和发生了什么（比如“阶段 2 到关卡了”），绝不会有研究内容：想法、结果、文件名和数字都不会发出去。名字也请不要写研究内容。":
        "A message only ever holds this name, the stage and what happened (such as \"stage 2 reached its gate\"), never research content: no idea, result, file name or number is sent. Please keep research content out of the name too.",
    "提醒渠道": "Channels", "发一条测试消息": "Send a test message", "正在发送…": "Sending…",
    "本机桌面通知不用设置。想在手机上收到，选一个渠道照着步骤做，一个就够。":
        "Notices on this computer need no setup. To get them on your phone, pick one channel and follow its steps; one is enough.",
    "渠道的密钥（主题名、key、SPT、webhook 地址）只存在这台电脑上你自己的用户文件夹里（<code>~/.easy-auto-research/notify.json</code>），不在项目文件夹里，不会进存档、不会被上传，也不会交给任何模型。保存之后，面板不会再完整显示它们，只显示最后 4 位，方便你认出是哪一个。这些渠道对你在这台电脑上的所有项目都有效。":
        "The channels' secrets (topic, key, SPT, webhook address) are kept only in your own user folder on this computer (<code>~/.easy-auto-research/notify.json</code>), not in the project folder: they never go into a save point, are never uploaded and are never given to any model. Once saved, the dashboard never shows them in full again, only the last 4 characters so you can tell which one it is. The channels apply to all your projects on this computer.",
    "手机提醒": "Phone messages", "关掉后只在这台电脑上提醒，不发到手机。": "When off, notices only appear on this computer, not on the phone.",
    "声音": "Sound", "电脑通知时响一声。": "Play a sound with notices on this computer.",
    "带上实验名": "Name the experiment", "实验的消息里写上实验和单元的名字（默认不写）。":
        "Messages about experiments name the experiment and unit (off by default).",
    "免打扰": "Quiet hours", "免打扰开始": "Quiet hours start", "免打扰结束": "Quiet hours end",
    "这段时间里，手机消息先攒着，结束后合成一条发出；电脑通知照常。":
        "During these hours phone messages are held and sent as one afterwards; notices on this computer appear as usual.",
    "关卡等你决定": "A gate is waiting for your decision", "组长等你批准，或在等你回复": "The lead waits for your approval or your reply",
    "实验跑完、失败或中断": "An experiment finished, failed or was interrupted",
    "组长出错停下（比如用量到了上限、登录失效）": "The lead stopped on an error (such as a usage limit or an expired sign-in)",
    "本机桌面通知": "Notices on this computer",
    "不用设置，默认就是开着的。": "No setup needed; it is on by default.",
    "Windows 上没弹出来：打开“设置 → 系统 → 通知”，允许 Windows PowerShell 发通知。":
        "Nothing appears on Windows: open Settings → System → Notifications and allow notifications from Windows PowerShell.",
    "Mac 上没弹出来：打开“系统设置 → 通知”，允许“脚本编辑器”发通知。":
        "Nothing appears on a Mac: open System Settings → Notifications and allow notifications from Script Editor.",
    "点上面的“发一条测试消息”试一下。": "Click \"Send a test message\" above to try it.",
    "ntfy（安卓和 iPhone 都能用）": "ntfy (Android and iPhone)", "主题名": "Topic",
    "在手机上安装 ntfy 应用（应用商店里搜 ntfy）。": "Install the ntfy app on your phone (search for ntfy in the app store).",
    "点“生成一个”，得到一个别人猜不到的主题名。": "Click \"Make one\" to get a topic nobody else can guess.",
    "在 ntfy 应用里点“+”，订阅下面显示的地址。": "In the ntfy app, tap \"+\" and subscribe to the address shown below.",
    "点“保存”，再发一条测试消息。": "Click \"Save\", then send a test message.",
    "Bark 的 key": "Bark key",
    "在 iPhone 的 App Store 安装 Bark。": "Install Bark from the App Store on your iPhone.",
    "打开 Bark，复制首页示例地址里 api.day.app/ 后面的那一串字符，那就是你的 key（整段地址粘进来也行）。":
        "Open Bark and copy the characters after api.day.app/ in the example address on its first screen: that is your key (pasting the whole address works too).",
    "粘贴到下面，点“保存”。": "Paste it below and click \"Save\".",
    "微信（WxPusher）": "WeChat (WxPusher)", "SPT（以 SPT_ 开头）": "SPT (starts with SPT_)",
    "在电脑浏览器里打开 wxpusher.zjiecode.com，找到“极简推送（SPT）”的说明页。":
        "In a browser on your computer, open wxpusher.zjiecode.com and find the page about simple push (SPT).",
    "用微信扫页面上的二维码并关注，会收到你自己的 SPT。": "Scan the QR code on that page with WeChat and follow; you receive your own SPT.",
    "把 SPT 粘贴到下面，点“保存”。": "Paste the SPT below and click \"Save\".",
    "飞书机器人": "Feishu bot", "webhook 地址": "Webhook address",
    "签名密钥（没开“签名校验”就不填）": "Signing secret (leave empty unless signature check is on)",
    "在飞书里建一个只有你自己的群（用已有的群也行）。": "In Feishu, make a group with only yourself in it (an existing group works too).",
    "打开群设置 → 群机器人 → 添加机器人 → 自定义机器人。": "Open the group settings → Bots → Add bot → Custom bot.",
    "复制机器人的 webhook 地址；如果勾了“签名校验”，把密钥也复制下来。":
        "Copy the bot's webhook address; if you ticked the signature check, copy its secret too.",
    "通用 Webhook（企业微信、钉钉、Slack、Discord）": "Other webhook (WeCom, DingTalk, Slack, Discord)",
    "在企业微信、钉钉、Slack 或 Discord 的群里添加一个 webhook 机器人。": "Add a webhook bot to a group in WeCom, DingTalk, Slack or Discord.",
    "复制它给你的 webhook 地址。": "Copy the webhook address it gives you.",
    "选对应的格式，粘贴地址，点“保存”。": "Choose the matching format, paste the address and click \"Save\".",
    "企业微信、钉钉（msgtype）": "WeCom, DingTalk (msgtype)", "格式": "Format",
    "显示": "Show", "隐藏": "Hide", "生成一个": "Make one", "保存": "Save", "删掉已保存的": "Delete saved",
    "已打开": "On", "还没设置": "Not set up",
    "已保存：{hint}": "Saved: {hint}", "（也保存了签名密钥）": " (signing secret saved too)", "还没有保存。": "Nothing saved yet.",
    "这个项目的“手机提醒”是关着的：平时不会发到手机，只有测试消息会发。":
        "\"Phone messages\" is off for this project: nothing goes to the phone except test messages.",
    "在 ntfy 应用里订阅这个地址：": "Subscribe to this address in the ntfy app: ",
    "已保存。密钥存在你的用户文件夹里，面板不会再完整显示它。":
        "Saved. The secret is kept in your user folder; the dashboard will not show it in full again.",
    "先在下面填好并保存，这个渠道才能打开。": "Fill in and save the fields below first; then the channel can be switched on.",
    "已关掉": "Switched off",
    "先填写再保存。": "Fill something in first, then save.",
    "这个渠道还没有保存过东西。": "Nothing is saved for this channel yet.",
    "删掉已保存的“{name}”设置吗？删掉后要重新填写。": "Delete the saved settings of \"{name}\"? You would have to fill them in again.",
    "已删掉": "Deleted",
    "没能生成：": "Could not make one: ", "没能生成：面板服务没有响应": "Could not make one: the dashboard server is not responding",
    "已生成。先在 ntfy 应用里订阅，再点“保存”。": "Done. Subscribe to it in the ntfy app first, then click \"Save\".",
    "没发出去": "Not sent", "已发送": "Sent",
    "没有打开任何提醒：先打开本机桌面通知或一个手机渠道。":
        "No channel is switched on: switch on notices on this computer or a phone channel first.",
    "没有发出去：面板服务没有响应": "Not sent: the dashboard server is not responding",
    "已保存：消息里的项目名是“{name}”": "Saved: messages will call the project \"{name}\"",
    "已保存：消息里的项目名用默认的“研究项目”": "Saved: messages will use the default name \"Research project\"",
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
    "先到“我的想法”页写下你的想法并保存，然后在 Claude 里输入 /kickoff":
        "Write your idea on the \"My idea\" page and save it, then type /kickoff to the lead",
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
    "到“我的想法”页写下想法并保存。": "Write your idea on the \"My idea\" page and save it.",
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
    (r"编程语言只能是 (.+)：(.+)", "The programming language must be one of {1}: {2}"),  # team_config.clean()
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
