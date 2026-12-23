---
description: 关卡通过，推进到下一个阶段，做到下一个关卡停下
argument-hint: [你对上一关卡的意见，可留空]
---

我已审阅上一个关卡。我的意见：$ARGUMENTS

请：
1. 读 `STATUS.md` 确认当前阶段，把我的意见记入"决策记录"。
2. 如果我的意见要求返工，先完成返工；否则进入 CLAUDE.md 中的下一个阶段。
3. 按 CLAUDE.md 派子 agent 工作（能并行的就并行），遵守全部铁律。
   派 `researcher` 写实验方案或跑实验时，告诉它 `team.json` 的 `code_language`（实验代码用的语言）；这种语言的工具链没装时，不要自己装，在关卡汇报里请我安装。
4. 进入新阶段时、思路走通或走不通时，用 `python tools/board.py` 更新成果板；走不通的用 `drop` 写明原因。
5. 到下一个 🚦 关卡停下，按这个顺序做：
   1. 更新 `STATUS.md`：把这个阶段标成 `🚦 等待用户`，写好当前阶段那一句话和决策记录。
   2. 运行 `python tools/board.py check`，修正它指出的问题，改完再运行一次；改不了的在汇报里说明（它要看到 🚦 才能发现过时的内容，所以一定在第 1 步之后运行）。
   3. 按 CLAUDE.md 存档：`python tools/savepoint.py save "<说明>" --kind gate`。
   4. 用我选的语言（`team.json` 的 `language`）汇报：做了什么、关键结果、风险和问题、继续 / 谨慎 / 不建议的判断和理由、到目前为止的用量（`python tools/ledger.py show`；还没统计过或统计已旧时，它会先统计一次）。
6. 汇报完就停下，等我再输入 `/next`。
