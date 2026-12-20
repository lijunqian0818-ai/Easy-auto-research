# 更新记录

这个文件记录这套流程本身（面板、工具、规则）的变化。某一个研究项目的决定写在 `STATUS.md` 的"决策记录"里。

## 2026-12-20
- 可以作为 Claude Code 插件安装：`/plugin marketplace add lijunqian0818-ai/Easy-auto-research`，`/plugin install easy-research@easy-auto-research`，再用 `/easy-research:new` 建项目、`/easy-research:update` 更新。新增 `tools/update.py`：只替换流程文件，研究内容不动；用户改过的文件保留，新版本放在旁边的 `.new`；更新前自动存档。新建的项目记录装的是哪个版本（`.workflow.json`，含插件版本）。`/easy-research:update` 和 GitHub 上最新发布的版本比较（连不上时退回插件副本），最后提示用户更新插件本身（`/plugin` → Installed → Update now，再 `/reload-plugins`）。上次保留下来的文件，之后可以用 `--overwrite` 换成新版本。`new_project.py`、`update.py` 新增 `--lang zh|en`；流程文件里写着本机个人文件夹路径时，不建项目、不更新。新建的项目不再带 `tests/` 和 `.github/`。README 补充：Windows 上插件路线需要 Git、桌面版怎么装、`/reload-plugins`；使用说明补充：不用插件的老项目第一次怎么更新。
- 面板新增"成果"页（`tools/board.py`，内容存在 `BOARD.json`）：一句话现状、思路、继续 / 谨慎 / 不建议的判断和可行性、风险、按阶段排列的阶段性成果、用量；走不通的思路折叠保留并写明原因。规则要求组长在进入阶段、到关卡、思路走通或走不通时更新；到关卡先把阶段标成 🚦，再运行 `board.py check`（会指出过时的建议、一句话现状和思路），再汇报。
- 用量统计（`tools/ledger.py`）：从本机 Claude Code、Codex、Antigravity 的会话记录里数这个项目用了多少 token、子 agent 跑了多久、外部审稿几次、实验多少小时，按阶段列在成果页；不换算成钱。每轮结束时（Stop 钩子）记下阶段的开始时间，面板不开也能按阶段分；`ledger.py show` 在没统计过或统计已超过 5 分钟时先统计一次。
- 关卡通知（`tools/notify.py`，面板新增"通知"页）：到关卡、实验跑完或中断、组长等你批准、组长出错停下时，电脑上弹通知，也可以推到手机（ntfy、Bark、WxPusher、飞书、企业微信 / 钉钉 / Slack / Discord 的 webhook）。消息只含项目昵称、阶段和事件，关卡消息写明关卡编号和怎么用 `/next` 回复；密钥存在 `~/.easy-auto-research/notify.json`，不进项目，`.claude/settings.json` 新增 `deny` 规则、团队规则也写明不许 Claude 读取它；有免打扰时段和每日上限。新增 StopFailure、SessionEnd 两个钩子。钩子命令改为在 Git Bash、PowerShell 和 sh 里都能运行（Windows 不装 Git 也能记录和通知）；Codex / Gemini 组长的钩子指向项目自己的 `tools/dashboard_hook.py`。
- 一句话装 skill：新队员 `skill-scout`（技能管家）和 `/add-skill`、`/loadout` 两个命令，工具 `tools/skills.py`。从 GitHub 找到 skill，下载到隔离区 `resources/skills_inbox/`，机器检查（脚本、钩子、可疑指令、隐藏字符；SKILL.md 开头只认 Claude Code 文档列出的字段，读不准的写法、和团队命令或队员重名的一律不能装；安装时重新检查一遍），判断是否适合这次的研究、是否和已装的重复，用户同意后才安装；没有许可证的建议只装在本机。可以推荐几套搭配，在面板"装备"页一键换上：已装备的研究流程 skill 在有空格时保留，确认框列出会卸下哪些。规则允许组长在用户明确同意后用 `skills.py install --equip` 改装备栏；`/add-skill`、`/loadout` 不受装备栏限制。
- 修复面板上 `idea.md` 不随组长的修改更新：改为按内容判断版本，未保存的编辑遇到外部修改时在"需要你处理"和标签页标题上提醒，草稿可以找回；第一次读取失败会自动重试。"我的想法"增加"组长整理的研究问题"和"目标结果"两个标签。面板可以直接打开项目里的文字和图片文件。
- 同一个项目只能开一个面板（Windows 上不再悄悄占用同一端口）；面板拒绝其他网站的请求和嵌入，不显示密钥类文件。
- 新增两项不靠模型的核查。`tools/check_refs.py`：对 `references.bib` 逐条查 Crossref、OpenAlex、arXiv，报告编号不存在、编号指向别的论文、找不到的文献。`tools/check_claims.py`：检查论文里带小数点或百分号的数字能否在 `experiments/results/` 里找到。规则要求组长在关卡 1、4、5 汇报前运行，有问题时不得建议通过。
- 为 Codex、Gemini 组长生成规则时不再带"ARS 用法"一节（它们用不了 ARS），给规则长度上限留出余量。
- 多层保存点。`tools/ckpt.py`：实验代码用它定时保存状态、按"种子 × 配置"记录完成情况，中断后重跑同一条命令即可续跑；`experiments/src/_template/` 是可以直接复制的例子。`tools/savepoint.py`：把整个项目存成 `.savepoints/` 里的 zip，可以列出、比较、恢复（恢复前自动再存一份，不删除任何文件），并能查看每个实验运行的进度。规则里要求组长在每个关卡汇报前、每次返工前存档；面板增加"存档"页。
- 面板可以在中文和英文之间切换（右上角）。选择存在 `team.json` 的 `language`，组长按它决定用哪种语言和用户交流；没有选时，面板跟随浏览器语言，并在第一次打开时把它存进 `team.json`，通知和组长也用这种语言。英文措辞集中在 `tools/i18n.py`。新增 `README.en.md`。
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
