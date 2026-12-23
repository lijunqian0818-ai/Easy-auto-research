---
name: new
description: Create a new research project folder with the Easy-auto-research workflow (rules, team members, tools, dashboard). Runs only when the user types /easy-research:new [folder]; never start it on your own.
argument-hint: "[folder]"
disable-model-invocation: true
---

# 新建一个研究项目

用户想新建一个研究项目。用用户说话的语言回答；按下面三步做，不做别的事。

1. **定文件夹。** 用户给的文件夹是："$ARGUMENTS"（引号里是空的，就是没有给）。
   - 没有给：问一次“项目放在哪个文件夹？不填就用默认位置”。默认位置是用户“文档”（Documents）文件夹里的 `my-research`；没有“文档”文件夹就用当前文件夹里的 `my-research`。
   - 只给了名字、没有路径：放在“文档”文件夹里。
   - 文件夹必须还不存在，或者是空的。已经有东西时，在名字后面加 `-2`、`-3`……，并告诉用户实际用了哪个名字。
2. **建项目。** 运行下面这条命令（两个路径都要带引号，文件夹名里可以有空格和中文；`<语言>` 用户说中文时写 `zh`，否则写 `en`）：

   ```
   python "${CLAUDE_PLUGIN_ROOT}/tools/new_project.py" "<文件夹>" --lang <语言>
   ```

   - 用户说过实验代码用哪种编程语言（Rust、C++、Julia 或 R）时，在命令末尾加上 `--code-lang rust`（C++ 写 `cpp`，Julia 写 `julia`，R 写 `r`）；没说就不加，默认 Python，之后可以在面板里改。
   - 找不到 `python`，或者它输出的是“Python was not found; run without arguments to install from the Microsoft Store”（Windows 自带的占位程序，它只会提示去 Microsoft Store 安装，不是真的 Python）：把 `python` 换成 `python3` 再试一次，同样这样判断。
   - 两个都不行：告诉用户“请先到 https://www.python.org/downloads/ 安装 Python（3.10 或更新）。Windows 安装程序第一页要勾选 Add python.exe to PATH。装好后请完全退出 Claude Code（关掉它所有的窗口）再重新打开，正在运行的 Claude Code 看不到新装的 Python；然后再输入一次 /easy-research:new”，然后停下。
   - 命令报了别的错：把它说的那句话告诉用户，然后停下。不要自己动手复制文件。
3. **告诉用户接下来做什么**（命令成功之后）：
   - 把新文件夹作为项目打开。桌面版：新建会话时选择这个文件夹。终端：`cd "<文件夹>"`，再运行 `claude`。
   - 在 `00_idea/idea.md` 里写下想法（也可以在面板里写）。
   - 输入 `/kickoff`，研究团队就开始工作。
   - 想看进度面板：Windows 双击 `启动面板.bat`，macOS / Linux 运行 `./start_dashboard.sh`（或者 `python tools/dashboard.py --open`）。

不要在现在这个会话里开始做研究：新项目的规则只有在那个文件夹里打开时才生效。

---

# Start a new research project

The user wants a new research project. Answer in the user's language; do the three steps below and nothing else.

1. **Choose the folder.** The folder the user gave is: "$ARGUMENTS" (empty quotes mean none was given).
   - None given: ask once, "Which folder should the project go in? Leave it empty for the default." The default is `my-research` inside the user's Documents folder; if there is no Documents folder, `my-research` inside the current folder.
   - Only a name, no path: put it inside the Documents folder.
   - The folder must not exist yet, or be empty. If it has something in it, add `-2`, `-3`, … to the name and tell the user which name was used.
2. **Create the project.** Run this command (keep both paths in quotes; spaces and non-English names in the folder are fine; for `<language>` write `zh` if the user writes Chinese, else `en`):

   ```
   python "${CLAUDE_PLUGIN_ROOT}/tools/new_project.py" "<folder>" --lang <language>
   ```

   - If the user said which programming language the experiment code should use (Rust, C++, Julia or R), add `--code-lang rust` at the end of the command (`cpp` for C++, `julia` for Julia, `r` for R); otherwise leave it out: the default is Python, and it can be changed later on the dashboard.
   - `python` is not found, or it prints "Python was not found; run without arguments to install from the Microsoft Store" (a Windows placeholder that only offers to install Python from the Microsoft Store; it is not Python): try once more with `python3` in its place, judged the same way.
   - Neither works: tell the user "Please install Python from https://www.python.org/downloads/ (3.10 or newer). On Windows, tick 'Add python.exe to PATH' on the installer's first page. Then quit Claude Code completely (close all of its windows) and open it again, because a Claude Code that is already running does not see the new Python, and type /easy-research:new again", and stop.
   - The command reports another problem: tell the user the sentence it printed, and stop. Do not copy files by hand.
3. **Tell the user what to do next** (after the command succeeded):
   - Open the new folder as the project. Desktop app: choose that folder when starting a new session. Terminal: `cd "<folder>"`, then run `claude`.
   - Write the idea in `00_idea/idea.md` (or in the dashboard).
   - Type `/kickoff`, and the research team starts working.
   - To watch progress in the dashboard: on Windows double-click `启动面板.bat`; on macOS / Linux run `./start_dashboard.sh` (or `python tools/dashboard.py --open`).

Do not start the research in this session: the new project's rules only apply when that folder is the one that is open.
