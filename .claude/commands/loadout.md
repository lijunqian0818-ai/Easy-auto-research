---
description: 根据已装的 skill 和当前的研究，推荐几套配装方案
argument-hint: [侧重点，比如 理论 / 实验 / 写作，可留空]
---

请帮我配装。侧重点：$ARGUMENTS

请：
1. 派 `skill-scout`（description 写"推荐配装"）：读 `00_idea/idea.md`、`00_idea/research_question.md`（有的话）、`STATUS.md` 的当前阶段、已装的 skill 和 `python tools/skills.py overlaps`，拟最多 3 套配装（每套不超过装备栏格数，每个 skill 一句理由），列出不适合这个研究的 skill 和功能重叠的几组，草稿写在 `.dashboard/loadout_draft.json`，用 `python tools/skills.py loadout save .dashboard/loadout_draft.json` 保存。把我写的侧重点原样转给它，并告诉它：**研究流程要用的 skill（`python tools/skills.py status --json` 里的 `workflow`）每套都要留着**；某一套确实不带其中某个时，要在那一套的理由里写明拿掉了哪个、为什么。
2. 用 `python tools/skills.py loadout show` 核对保存的内容，用我选的语言（`team.json` 的 `language`）、用大白话简要告诉我：每套叫什么、适合什么时候用；哪些 skill 不适合；哪些重复了、建议留哪个。`loadout show` 提醒某一套漏了流程要用的 skill 时，原样告诉我：换上那一套，流程里对应的步骤（文献综述、筛选、审稿等）会被跳过。
3. 告诉我：配装方案已经放在面板的"装备"页，点一下就能换上其中一套。
4. **你自己不要改 `team.json`**，也不要安装或卸下任何 skill。觉得缺某类 skill 时，可以建议我用 `/add-skill` 去找。
