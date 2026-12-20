# 更新记录

这个文件记录这套流程本身（面板、工具、规则）的变化。某一个研究项目的决定写在 `STATUS.md` 的"决策记录"里。

## 2026-12-20
- 面板可以在中文和英文之间切换（右上角）。选择存在 `team.json` 的 `language`，组长按它决定用哪种语言和用户交流；没有选时，面板跟随浏览器语言。英文措辞集中在 `tools/i18n.py`。新增 `README.en.md`。
- 新增 `CLAUDE.en.md` 和 `GUIDE.en.md`：团队规则和使用说明的英文译本，给人看。团队执行的仍是 `CLAUDE.md`；改了它之后要同步更新译本（测试会检查两边的章节数是否一致）。

## 2026-12-19
- 面板增加"阵容 / 装备 / 设备"三页，配置存入 `team.json`。
- 新增 `tools/inventory.py`（探测本机的模型命令行、算力设备、已装 skill）和 `tools/team_config.py`（读写配置）。
- 审稿脚本拒绝调用被停用的审稿人，以及和组长同一家族的模型（退出码 4）；新增 Claude 审稿人；审稿模型改在空的临时文件夹里运行。
- 组长可以切换为 GPT（Codex）：新增 `tools/adapt.py`，以 `CLAUDE.md` 和 `.claude/` 为唯一源头生成 Codex 用的文件。
  已实测：规则加载、skill 可见、自定义队员可派出、面板能记录 Codex 的活动。未实测：一次完整的研究阶段，以及 Claude 命令行审稿。
- 以 Apache-2.0 许可证公开发布。
- 组长可以切换为 Gemini（Antigravity）。已实测（Antigravity CLI 1.6.1）：规则加载、skill 可见、自定义队员可派出并能运行命令、面板能记录它的活动。未实测：一次完整的研究阶段。
- 装备栏对非 Claude 组长生效：装备的个人 skill 和项目 skill 会复制到 `.agents/skills/`。
- 审稿人的模型和推理强度可以在面板"阵容"页选，存在 `team.json` 的 `reviewer_options`。
- 面板"总览"页增加"开始之前"检查清单。
- 新增 `tools/new_project.py`（建一个只带流程的新项目）、`start_dashboard.sh`、自动化测试和 CI。
- `team.json` 不再进仓库，第一次使用时按默认值创建；`STATUS.md` 恢复为未开始的模板。
- 文档和配置里去掉了只属于某一台电脑的内容（账号可用的模型、登录状态、系统环境）；组长模型的选择移到 `.claude/settings.local.json`。

## 2026-11-30
- 建立研究团队框架：团队规则、三个队员、快捷命令、外部审稿、搜索与下载工具、面板。
