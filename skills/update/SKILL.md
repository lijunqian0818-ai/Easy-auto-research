---
name: update
description: Bring the workflow files (rules, team members, tools, dashboard) of the open Easy-auto-research project up to the newest version without touching the research. Runs only when the user types /easy-research:update; never start it on your own.
disable-model-invocation: true
---

# 更新研究项目里的流程

用户想把当前研究项目里的流程（规则、队员、工具、面板）换成最新版本。用用户说话的语言回答；按下面的步骤做，不做别的事。研究内容（想法、文献、理论、实验、论文、审稿意见、进度、团队设置）这个工具一概不碰。

1. **确认项目。** 现在打开的文件夹应该是一个研究项目（里面有 `CLAUDE.md` 和 `tools/`）。不是的话，告诉用户先打开研究项目的文件夹再输入 /easy-research:update，然后停下。
2. **找到 Python。** 运行 `python --version`。找不到命令、版本低于 3.10，或者输出的是“Python was not found; run without arguments to install from the Microsoft Store”（Windows 自带的占位程序，它只会提示去 Microsoft Store 安装，不是真的 Python），都算没有；这时把 `python` 换成 `python3` 同样试一次，后面的命令都用能用的那个。
   - 两个都没有：告诉用户“请先到 https://www.python.org/downloads/ 安装 Python（3.10 或更新）。Windows 安装程序第一页要勾选 Add python.exe to PATH。装好后请完全退出 Claude Code（关掉它所有的窗口）再重新打开，正在运行的 Claude Code 看不到新装的 Python；然后再输入一次 /easy-research:update”，然后停下。
3. **先看计划，和最新发布的版本比。** 运行下面这条命令，不要加 `--yes`；这样什么都不会改，只列出会发生什么。它从 GitHub 取这个流程公开的最新版本来比较（不发送任何关于用户或项目的信息，下载的东西一概不运行）。`<项目文件夹>` 换成当前研究项目的完整路径，路径都带引号；`<语言>` 用户说中文时写 `zh`，否则写 `en`：

   ```
   python "${CLAUDE_PLUGIN_ROOT}/tools/update.py" --download --project "<项目文件夹>" --lang <语言>
   ```

   - 报告说没能从 GitHub 下载（多半是没有网络）：告诉用户“连不上 GitHub，这次改为和这台电脑上的插件副本比较；它可能不是最新版本”，然后运行下面这条命令代替上面那条，后面第 5 步也用它：

     ```
     python "${CLAUDE_PLUGIN_ROOT}/tools/update.py" --from "${CLAUDE_PLUGIN_ROOT}" --project "<项目文件夹>" --lang <语言>
     ```

   - 命令报了别的错：把它说的那句话告诉用户，然后停下。
4. **用大白话讲给用户听：** 会新增几个文件、替换几个文件；哪些文件用户改过所以保留原样（新版本会放在旁边的 `<文件名>.new`）；研究内容不会动；动手之前会先自动存档，可以撤销。
   - 报告说“已经是最新的”：告诉用户不用更新，跳到第 7 步。
   - 报告说给组长用的活动记录钩子还指向另一个文件夹：告诉用户这个项目被复制或移动过，面板因此看不到组长的活动；用户同意后照第 5 步加 `--yes` 运行，会重新生成这些文件。
   - 报告说这个项目是在有安装记录之前建的：问用户有没有自己改过规则或工具。没改过，可以在第 5 步的命令里再加 `--overwrite`，让这些文件直接换成新版本（旧版本都在存档里，`settings.json` 仍然不会被替换）；改过或拿不准，就不加。上次更新保留下来、旁边还有 `.new` 的文件，用户后来确定没改过的，同样可以加 `--overwrite`。
5. **用户明确同意之后**，把第 3 步实际用的那条命令加上 `--yes` 再运行一次。用户没有说同意就不要运行。
6. **汇报结果：** 存档编号、新增 / 替换 / 保留了哪些文件。然后：
   - 有 `.new` 文件：告诉用户是哪些，问要不要现在合并。用户同意后再合并，合并完把 `.new` 删掉。
   - 报告列出了 `.claude/settings.json` 里新增的权限或钩子：逐条告诉用户它是做什么的，用户同意后才把它加进 `.claude/settings.json`。报告说某个钩子要“换成”新写法的，用新的那一行替换原来那一行，不要两条都留。
   - 面板开着的话，请用户关掉重新打开一次。
7. **插件本身也要更新一次**（用 /easy-research:new 新建项目时用的是它）。Claude Code 不会自动更新这个插件，告诉用户：在 Claude Code 里输入 `/plugin`，到 **Installed**（已安装）页选 easy-research，再选 **Update now**；或者在终端里运行 `claude plugin update easy-research@easy-auto-research`。然后输入 `/reload-plugins`。想以后自动更新：`/plugin` → **Marketplaces** 页 → 选 easy-auto-research → 打开自动更新。这一步由用户自己做，你不要替用户运行。

---

# Update the workflow in a research project

The user wants the workflow in the open research project (rules, team members, tools, dashboard) brought up to the newest version. Answer in the user's language; follow the steps below and do nothing else. The research itself (idea, literature, theory, experiments, paper, reviews, progress, team settings) is never touched by this tool.

1. **Check the project.** The folder that is open should be a research project (it has `CLAUDE.md` and `tools/`). If it is not, tell the user to open the research project's folder first and type /easy-research:update again, and stop.
2. **Find Python.** Run `python --version`. It counts as missing when the command is not found, when the version is older than 3.10, or when it prints "Python was not found; run without arguments to install from the Microsoft Store" (a Windows placeholder that only offers to install Python from the Microsoft Store; it is not Python). Then try `python3` the same way, and use whichever works in the commands below.
   - Neither works: tell the user "Please install Python from https://www.python.org/downloads/ (3.10 or newer). On Windows, tick 'Add python.exe to PATH' on the installer's first page. Then quit Claude Code completely (close all of its windows) and open it again, because a Claude Code that is already running does not see the new Python, and type /easy-research:update again", and stop.
3. **Look at the plan first, against the newest published version.** Run this command without `--yes`; that changes nothing and only lists what would happen. It fetches the newest public version of the workflow from GitHub to compare with (nothing about the user or the project is sent, and nothing downloaded is run). Replace `<project folder>` with the full path of the open research project and keep the paths in quotes; for `<language>` write `zh` if the user writes Chinese, else `en`:

   ```
   python "${CLAUDE_PLUGIN_ROOT}/tools/update.py" --download --project "<project folder>" --lang <language>
   ```

   - It says the new version could not be downloaded from GitHub (most likely there is no network): tell the user "GitHub cannot be reached, so this time I compare with the copy of the plugin on this computer, which may not be the newest version", then run this command instead, and use it in step 5 too:

     ```
     python "${CLAUDE_PLUGIN_ROOT}/tools/update.py" --from "${CLAUDE_PLUGIN_ROOT}" --project "<project folder>" --lang <language>
     ```

   - The command reports another problem: tell the user the sentence it printed, and stop.
4. **Explain it in plain words:** how many files will be added and replaced; which files the user changed and therefore keep as they are (the new version goes next to each as `<name>.new`); the research is not touched; a save point is made first, so the update can be undone.
   - The report says "already up to date": tell the user there is nothing to update, and go to step 7.
   - The report says the lead's activity hooks still point at another folder: tell the user the project was copied or moved, so the dashboard does not see the lead's activity; once the user agrees, run step 5 with `--yes` and those files are generated again.
   - The report says the project was made before installations were recorded: ask whether the user ever changed the rules or the tools. If not, `--overwrite` may be added to the command in step 5 so those files are replaced by the new versions (the old ones are in the save point; `settings.json` is still never replaced). If they did, or are not sure, leave it out. Files that an earlier update kept (a `.new` copy is still next to them) can be taken the same way with `--overwrite`, once the user is sure they never changed them.
5. **Only after the user clearly agrees**, run the command step 3 actually used again with `--yes` added. Without a yes from the user, do not run it.
6. **Report the result:** the save point's id and which files were added, replaced and kept. Then:
   - There are `.new` files: say which, and ask whether to merge them now. Merge only after the user agrees, and delete each `.new` file once merged.
   - The report lists permissions or hooks that are new in `.claude/settings.json`: tell the user what each one does, and add it to `.claude/settings.json` only after the user agrees. Where the report says a hook should be replaced by a new form, put the new line in place of the old one; never keep both.
   - If the dashboard is open, ask the user to close it and open it again.
7. **Update the plugin itself too** (/easy-research:new makes new projects from it). Claude Code does not update this plugin by itself, so tell the user: in Claude Code type `/plugin`, go to the **Installed** tab, select easy-research and choose **Update now**; or run `claude plugin update easy-research@easy-auto-research` in a terminal. Then type `/reload-plugins`. To have it update by itself from now on: `/plugin` → **Marketplaces** tab → select easy-auto-research → turn auto-update on. The user does this step; do not run it for them.
