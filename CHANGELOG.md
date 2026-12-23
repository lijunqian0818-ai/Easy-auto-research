# 更新记录

这个文件记录这套流程本身（面板、工具、规则）的变化。某一个研究项目的决定写在 `STATUS.md` 的"决策记录"里。

## 2026-12-20（未发布）
- README 开头加了 15 秒的面板演示（`docs/demo.webp` 动图，`docs/demo.mp4` 高清视频，用演示项目录制）。`docs/` 不会复制进新建的研究项目，也不打进桌面 app。
- 面板改版：以黑色为主，只用一个紫色强调色，状态颜色调暗；左侧栏分"研究"（主页、成果、我的想法、任务记录）和"设置"（阵容、装备、设备、存档、通知）两组，语言按钮在侧栏底部；新的"主页"有四张概览卡片、"开始之前"清单、待办（每项都有"去处理"按钮直达对应页面）、研究进度和团队成员。窗口窄时侧栏收成图标列，再窄变成顶部横条。组长更新了研究问题或目标结果、而你还没打开"我的想法"页看过时，侧栏和主页会提示，不会再被误记为"已看过"。文字对比度达到 WCAG AA。桌面 app 的页面换成同一套样式，新建项目时可以选主要编程语言。
- 新增 `app-rs/`：用 Rust（tao + wry）写的桌面 app，接口、安全机制和设置文件与 `app/launcher.py` 相同，程序更小、启动更快、内存更少（对比见 `app-rs/README.md`）。还在试验阶段：发布仍用 PyInstaller 版，CI 新增在 Windows、macOS、Linux 上测试和构建它的任务。
- `ckpt.py run`：外层程序被强行结束时，实验程序也随之结束，不会留下两个程序同时写同一个单元；`--config` 可以写成 `key=value`（Windows PowerShell 5.1 里也能用），记下的续跑命令也用这种写法；`bin/x.exe` 这样带斜杠的相对路径按项目文件夹解析。项目路径含非 ASCII 字符、而本机 Rust 是 windows-gnu 工具链时，检查清单提示把 `target-dir` 设到纯英文路径。
- 每个研究项目可以选实验代码的主要编程语言：`team.json` 新增 `code_language`（`python` 默认、`rust`、`cpp`、`julia`、`r`），面板保存时校验，不认识的值会被拒绝；旧的 `team.json` 没有这一项时按 Python。`new_project.py` 新增 `--code-lang`，`/easy-research:new` 在用户说了语言时带上它；更新流程（`update.py`）不动 `team.json`，选择保持不变。规则（`CLAUDE.md`、`researcher`、`/next`）写明：实验代码用这种语言写，各语言的环境约定（Rust 用 Cargo workspace 并提交 `Cargo.lock`、C++ 用 CMake Release 构建、Julia 用 `Project.toml` / `Manifest.toml`、R 用 renv）和固定随机种子的写法；流程工具和画图仍用 Python；工具链没装时组长在关卡请用户安装，团队不自己装。
- 其他语言的实验也能续跑：`python tools/ckpt.py run <实验名> <单元名> -- <命令>` 把任何程序当作一个单元来跑，由它持有锁、维护 `state.json`、记下续跑命令，程序只需按约定从 `CKPT_RESUME_DIR` 接上、写 `checkpoints/step_XXXXXXXX/`（最后写 `DONE`）和 `result.json`；`savepoint.py runs` 和面板照常显示进度。存档不再收进 `experiments/target/`、`experiments/build/`、`experiments/renv/library/` 这些构建产物，`.gitignore` 也忽略它们。
- 面板的检查清单：选了 Python 以外的语言而本机没有对应工具链（cargo；C++ 编译器和 cmake；julia；Rscript）时，列出一项并给出官方安装地址；`inventory.py` 列出各语言工具链的版本。
- 为 Codex、Gemini 组长内嵌规则时，去掉只和 Claude Code 自己的模型有关的一行，给规则长度上限留出余量。

## 2026-12-20（v0.4.0 发布后）
- 修复 Windows 免安装版：用浏览器下载、再用资源管理器解压后，文件都带着"来自网络"标记，.NET 拒绝加载窗口组件，app 不出自己的窗口，而是退回到浏览器里打开。打包时在程序旁边加上 `Easy Auto Research.exe.config`（`loadFromRemoteSources`），带标记也能正常弹出窗口。
- README：Windows 11 开着"智能应用控制"时，没有签名的安装程序会被直接拦下，而且没有"仍要运行"按钮；补充说明改用免安装版，再不行就作为 Claude Code 插件安装。

## 2026-12-20
- 桌面 app 和安装包（`app/`）：Windows 的 `.exe` 安装程序（不需要管理员权限）和 macOS 的 `.dmg`（Apple 芯片和 Intel 各一个），由 GitHub Actions（`.github/workflows/release.yml`）在打版本标签时自动构建并发布到 Releases。app 会检查 Python、Git 和 Claude Code，缺哪个就在用户点"安装"后打开一个看得见的窗口，从官方来源安装（winget、Claude 官方安装脚本、Apple 命令行工具、Homebrew）。它还能新建项目并写下想法、列出用户的项目，并打开面板、Claude Code（可直接运行 `/kickoff`）或文件夹；用 app 自带的新版流程更新项目时先预览。页面只在 127.0.0.1 上、用随机端口和随机口令，别的网页不能让它做任何事。新项目记录 app 的版本（`.release`）。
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
- 修复端到端测试发现的问题：
  - 新建项目：不能再把新项目建在另一个研究项目（或模板）的文件夹里面，免得外层项目的存档把它一起存进去、恢复时把它改回旧样子；Windows 上文件夹名含有 `< > : " | ? *` 或以空格、句点结尾时，用一句话说明，不再显示系统报错；`--lang en` 会写进新项目的 `team.json`，新项目的工具从一开始就说英文。
  - README 的"直接下载"路线改为先用 `new_project.py` 建自己的项目文件夹，再写想法、`/kickoff`；写明怎么下载 ZIP、在哪里打开终端、`../` 是什么意思，中英文步骤一致。
  - `make_shortcut.py`：`--help` 只显示用法，不认识的参数会报错；桌面快捷方式已经指向别的项目时不再悄悄改掉它，要改得加 `--force`。`team_config.py --help` 只显示用法，不再顺手创建 `team.json`（改设置仍然只在面板里）。
  - 面板：`STATUS.md` 里一行格式奇怪的内容不会再让面板卡住（用量统计和通知读这个表时也一样）；"最近改动的文件"不再顺着 Windows 的目录链接（junction）绕圈或列出项目外的文件；文件查看器不再显示 `.claude/settings.json` 和 `.mcp.json`；端口号超出范围时直接说端口不对，而不是"端口都被占用"。
  - `board.py --help` 里的完整例子按顺序照抄就能运行。
  - 隐私：面板的活动记录不再存下命令行全文，命令前面写的 `TOKEN=...` 之类的密钥也不会被记下。
  - 英文项目：`savepoint.py`、`ckpt.py`、`adapt.py`、`inventory.py` 和实验模板按 `team.json` 的语言输出英文；`/cross-review` 用你选的语言汇报。
  - 存档：恢复整个项目时，存档之后才写进 `STATUS.md` 的决策记录会保留下来；实验记下的续跑命令不再带上只用于测试的参数（如 `--crash-at`），失败的实验提示先修好原因再重跑。
  - 通知：什么都没发出去时（免打扰或到了每日上限）不再说"发出了 1 条"；组长是 Codex 时，关卡消息提示输入 `$next`，而不是 `/next`。
  - 更新：钩子只改了触发条件时，提示"替换"旧的那条而不是再加一条；用 `--overwrite` 换掉的、你改过的文件单独列出；撤销提示里补上重新生成其他组长文件的那一步；`adapt.py` 在英文项目里说英文；`update.py --help` 不再说会更新测试；项目被复制或移动后，Codex / Gemini 组长的钩子会改指向新位置。
  - skill：`loadout save` 遇到格式不对的列表时给出说明，不再报 Python 错误；状态页和面板不再相信被手改过的检查结果；`vet` 对安装时会被拒绝的名字直接判为不能装；内置命令名单补上了 Claude Code 现有的命令（如 `statusline`）。
  - 搜索：arXiv 搜索会忽略 for、the、and 这类常用词和括号，粘贴论文标题或 `O(1/t)` 这样的写法也能搜到；没有结果时会明确说没有结果。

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
