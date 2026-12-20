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
- **本地面板**：实时看每个成员在做什么，并在几页里配置团队、查看存档：
  - 阵容：选谁当组长（Claude、GPT 或 Gemini），启用或停用外部审稿人，为每位审稿人选模型；
  - 装备：像装备栏一样选组长可以调用的 skill；
  - 设备：看本机 CPU、内存、GPU 和云端选项，决定实验能用哪些。

## 需要什么

- Python 3.10 以上（面板和工具只用标准库；运行测试需要 3.11 以上）。
- [Claude Code](https://claude.com/claude-code)（桌面版或命令行版）当组长。
- 可选：Codex CLI（GPT）和 Antigravity CLI（Gemini）当外部审稿人。没有它们时，审稿请求会写成文件，由你手动粘贴到对应的应用里。
- 可选：Claude Code 的 academic-research-skills 插件，用于文献综述、筛选、核查和模拟审稿。

## 怎么开始

1. 下载或克隆这个仓库，用 Claude Code 打开这个文件夹。
2. 在 `00_idea/idea.md` 里写下你的想法。
3. 在 Claude 里输入 `/kickoff`。
4. 想看面板：运行 `python tools/dashboard.py --open`（Windows 可以双击 `启动面板.bat`，macOS / Linux 可以运行 `./start_dashboard.sh`）。面板"总览"页最上面的"开始之前"会告诉你还缺什么。

这个仓库本身是模板。做自己的研究时，建议先建一个单独的项目文件夹，不要把没发表的想法放进公开仓库：

```
python tools/new_project.py ../my-research
```

详细说明见 [使用说明.md](使用说明.md)，团队规则和完整流程见 [CLAUDE.md](CLAUDE.md)。

## 文件夹

| 位置 | 内容 |
|---|---|
| `CLAUDE.md` | 团队规则和流程，唯一的源头 |
| `.claude/` | 三个队员的角色设定、快捷命令、面板的记录钩子 |
| `tools/` | 面板（`i18n.py` 是英文翻译表）、外部审稿、搜索、下载、本机探测、换组长的生成器、新建项目 |
| `tests/` | 工具的自动化测试：`python -m unittest discover -s tests` |
| `team.json` | 团队配置，第一次打开面板时自动创建，由面板写入（不进仓库） |
| `00_idea/` `literature/` `theory/` `experiments/` `paper/` `reviews/` | 研究各阶段的产出 |

## 必须知道的事

- AI 会犯错，尤其是数学证明。多个模型都审过也不代表一定对，关键结论请自己核对。
- 大多数会议和期刊要求披露 AI 的使用情况，投稿前请对照目标会议的政策。
- 一个完整项目会消耗很多模型额度。

## 许可证

[Apache-2.0](LICENSE)
