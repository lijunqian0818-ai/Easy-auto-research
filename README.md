# Easy-auto-research

中文 | [English](README.en.md)

一套多 AI 协作的科研流程：一个模型当组长，带三个队员（查文献、做研究、写论文），再请别家的模型当独立审稿人，把一个想法推进成一篇理论和实验兼备的论文。你只在 5 个关卡上做决定。

A multi-agent research workflow: one model leads a small team (literature scout, researcher, writer), models from other vendors review the work independently, and you approve at five gates.

> 目前是早期版本，面向 optimization × AI 方向，面板可以在中文和英文之间切换（右上角），组长会用你选的语言和你交流；团队规则和使用说明另有英文译本（`CLAUDE.en.md`、`GUIDE.en.md`）。组长为 Claude 的流程最完整；组长为 GPT（Codex）或 Gemini（Antigravity）是试验功能，只验证过各个机制，还没有跑完过一个完整的研究阶段。

## 它能做什么

- **6 个阶段、5 个关卡**：澄清想法 → 文献与新颖性 → 理论与实验方案 → 实验 → 写作 → 审稿与定稿。到关卡必须停下等你决定。
- **跨模型审查**：证明、新颖性判断和论文都要经过别家模型的独立审查；和组长同一家的模型不能当审稿人。
- **引用和数字的自动核查**：脚本逐条核对参考文献是否真实存在、编号是否对得上，并检查论文里的数字是否出自结果文件。不靠模型自觉。
- **多层保存点**：实验每 10 分钟自动保存、中断后重跑同一条命令即可接上；每个关卡前自动给整个项目存档，随时可以回退。
- **成果页**：一条直白的线告诉你现在到哪了、思路是什么、建议继续还是不建议、风险和可行性、阶段性成果，以及到目前用了多少 token 和算力；走不通的思路会收起并写明原因。
- **关卡通知**：到关卡、实验跑完或中断、组长在等你批准时，电脑上弹通知，也可以推到手机（ntfy、Bark、微信、飞书等）。通知里只有项目昵称、阶段和事件，不带研究内容。
- **一句话装技能**：对组长说"这个 skill 不错，想用来做研究"，它会去 GitHub 找到、放进隔离区做安全检查、判断是否适合这次的想法、是否和已有的重复，你同意后才装好；还能根据已装的技能推荐几套搭配。
- **本地面板**：实时看每个成员在做什么，并在几页里配置团队、查看存档：
  - 阵容：选谁当组长（Claude、GPT 或 Gemini），启用或停用外部审稿人，为每位审稿人选模型；
  - 装备：像装备栏一样选组长可以调用的 skill；
  - 设备：看本机 CPU、内存、GPU 和云端选项，决定实验能用哪些。

## 需要什么

- Python 3.10 以上（面板和工具只用标准库；运行测试需要 3.11 以上）。
- [Claude Code](https://claude.com/claude-code)（桌面版或命令行版）当组长。
- Windows 上用插件安装时还需要 [Git for Windows](https://git-scm.com/download/win)（Claude Code 用它下载插件）。直接下载这条路不需要 Git。
- 可选：Codex CLI（GPT）和 Antigravity CLI（Gemini）当外部审稿人。没有它们时，审稿请求会写成文件，由你手动粘贴到对应的应用里。
- 可选：Claude Code 的 academic-research-skills 插件，用于文献综述、筛选、核查和模拟审稿。

## 怎么开始

**推荐：作为 Claude Code 插件安装（不用懂 GitHub）。** 在 Claude Code 里依次输入：

```
/plugin marketplace add lijunqian0818-ai/Easy-auto-research
/plugin install easy-research@easy-auto-research
/easy-research:new
```

最后一条会帮你建一个研究项目文件夹，并告诉你接下来怎么做：用 Claude Code 打开那个文件夹，写下想法，输入 `/kickoff`。新项目的语言按你和它说话的语言设好（中文或英文）；想换时，打开面板点右上角的 **中文** / **English**，组长也会改用这种语言和你交流。

遇到问题时：

- 第一条报错说找不到 `git`（`'git' not found`）：安装 [Git for Windows](https://git-scm.com/download/win)，完全退出 Claude Code 再打开，重新输入。
- 在桌面版里输入这几条命令不起作用：点输入框旁边的 **+** → **Add plugins**（或 **Plugins** → **Browse plugins**）打开插件浏览器来装；也可以在终端里运行一次 `claude plugin marketplace add lijunqian0818-ai/Easy-auto-research` 和 `claude plugin install easy-research@easy-auto-research`（同一台电脑上，终端和桌面版装的插件是通用的）。
- 装好后输入 `/` 看不到 `/easy-research:new`：输入 `/reload-plugins`，或者新开一个会话。

**以后更新：** 在研究项目里输入 `/easy-research:update`。它会和 GitHub 上最新发布的版本比较，先列出会改哪些文件、自动存档，你同意后才更新，研究内容不会被动。插件本身 Claude Code 默认不会自动更新：输入 `/plugin`，在 **Installed** 页选 easy-research → **Update now**（或在终端运行 `claude plugin update easy-research@easy-auto-research`），再输入 `/reload-plugins`。想让它以后自动更新：`/plugin` → **Marketplaces** 页 → 选 easy-auto-research → 打开自动更新。

**也可以直接下载：**

1. 下载：在这个仓库的 GitHub 页面点绿色的 **Code** → **Download ZIP**，把它解压（会用 git 的话也可以 `git clone`）。解压出来的文件夹是模板，是公开的，不要在里面做研究。
2. 在这个文件夹里打开终端（Windows：在文件资源管理器里打开这个文件夹，在空白处右键 → **在终端中打开**，Windows 10 是按住 Shift 再右键 → **在此处打开 PowerShell 窗口**。解压后如果里面还套着一层同名文件夹，要进到能看见 `tools` 文件夹的那一层；macOS / Linux：打开终端，用 `cd` 进入这个文件夹），运行：
   ```
   python tools/new_project.py ../my-research
   ```
   它会在模板文件夹**旁边**（`../` 的意思是"上一层"，也就是和模板文件夹并排）新建你自己的研究项目文件夹 `my-research`。没发表的想法只放在这里。
3. 用 Claude Code 打开新建的 `my-research` 文件夹。
4. 想看面板：在 `my-research` 里双击 `启动面板.bat`（Windows），或在那里的终端运行 `./start_dashboard.sh`（macOS / Linux）或 `python tools/dashboard.py --open`。点右上角的 **中文** / **English** 可以换语言，组长也会改用这种语言和你交流。
5. 在 `00_idea/idea.md` 里写下你的想法（也可以写在面板"总览"页的"我的想法"里并保存）。
6. 在 Claude 里输入 `/kickoff`。

面板"总览"页最上面的"开始之前"会告诉你还缺什么。

详细说明见 [使用说明.md](使用说明.md)，团队规则和完整流程见 [CLAUDE.md](CLAUDE.md)。

## 文件夹

| 位置 | 内容 |
|---|---|
| `CLAUDE.md` | 团队规则和流程，唯一的源头 |
| `.claude/` | 队员的角色设定、快捷命令、面板的记录钩子 |
| `tools/` | 面板（`i18n.py` 是英文翻译表）、外部审稿、搜索、下载、本机探测、换组长的生成器、新建项目 |
| `tests/` | 这个模板自己的自动化测试：`python -m unittest discover -s tests`（新建的研究项目里没有它） |
| `team.json` | 团队配置，第一次打开面板时（或用 `new_project.py --lang` 新建项目时）自动创建，由面板写入（不进仓库） |
| `00_idea/` `literature/` `theory/` `experiments/` `paper/` `reviews/` | 研究各阶段的产出 |

## 必须知道的事

- AI 会犯错，尤其是数学证明。多个模型都审过也不代表一定对，关键结论请自己核对。
- 大多数会议和期刊要求披露 AI 的使用情况，投稿前请对照目标会议的政策。
- 一个完整项目会消耗很多模型额度。

## 许可证

[Apache-2.0](LICENSE)
