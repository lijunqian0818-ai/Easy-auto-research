---
description: 从 idea.md 开始一个新的研究项目（阶段 0 → 阶段 1，到关卡 1 停下）
---

按照 CLAUDE.md 的流程启动研究项目：

1. 读 `00_idea/idea.md` 和 `STATUS.md`。
2. 执行阶段 0：如果想法有不清楚的地方，一次性向我提出最多 5 个问题，等我回答后再继续。
3. 写好 `00_idea/research_question.md` 后，执行阶段 1（文献与新颖性）。
4. 阶段 0 结束和到关卡时，用 `python tools/board.py` 写好成果板（一句话现状、思路主线、判断与可行性、风险、阶段性成果），并告诉我整理后的研究问题在面板"我的想法"的第二个标签"组长整理的研究问题"里。
5. 到 🚦 关卡 1 停下，按这个顺序做：
   1. 更新 `STATUS.md`：把阶段 1 标成 `🚦 等待用户`，写好当前阶段那一句话和决策记录。
   2. 运行 `python tools/board.py check`，修正它指出的问题，改完再运行一次；改不了的在汇报里说明（一定在第 1 步之后运行）。
   3. 按 CLAUDE.md 存档：`python tools/savepoint.py save "<说明>" --kind gate`。
   4. 用我选的语言（`team.json` 的 `language`）向我汇报：最接近的工作、撞车风险、你的建议（继续 / 调整方向 / 放弃）、到目前为止的用量（`python tools/ledger.py show`），并附上 `literature/deep_research_prompt.md`，方便我拿去 Gemini / ChatGPT 做补充检索。
6. 汇报完就停下，等我输入 `/next`。

$ARGUMENTS
