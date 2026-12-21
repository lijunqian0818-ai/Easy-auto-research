# User guide (for newcomers)

> English translation of [使用说明.md](使用说明.md).

This folder is an "AI research team". One model is the lead (Claude by default). It directs several AI team members (one finds literature, one does the research, one writes the paper, plus a skill scout that helps you choose skills) and asks models from other vendors (GPT, Gemini) to act as outside reviewers.
Your role is the **advisor**: you decide at five gates and leave the rest of the work to them.

---

## 1. One-time setup (about 15 minutes)

Open the dashboard (see "The team dashboard"). "Before you start" on the Home page tells you what is ready and what still needs attention. Each item is explained below.

> **The desktop app makes this easiest.** Download the installer from the [Releases page](https://github.com/lijunqian0818-ai/Easy-auto-research/releases/latest) (`.exe` for Windows, `.dmg` for macOS) and open **Easy Auto Research**:
> - "Before you start" checks for Python, Git and Claude Code. Click "Install" for a missing one: a window opens and installs it from its official source, so you can watch every step, and you confirm any terms there yourself.
> - "New research project" makes the project folder and can take down your idea.
> - Under "My projects", each project has buttons to open its dashboard, open it in Claude Code, open its folder, or update its workflow.
>
> The app never signs in to anything for you: the first time Claude Code opens, you sign in yourself on the official page. Claude Code needs a paid Claude plan (such as Pro or Max) or a Console (API) account; the free plan does not include it. For macOS there is one installer for Apple silicon and one for Intel: pick the one for your Mac. The installers are not paid-signed, so the first launch shows a one-time system warning; see the README for what to click. The app keeps its own settings (only the list of projects and the language) in its own folder: `%APPDATA%\EasyAutoResearch` on Windows, `~/Library/Application Support/EasyAutoResearch` on macOS.

### 1. The lead: Claude Code
Install [Claude Code](https://claude.com/claude-code) (desktop app or command line) and open this project folder with it. Which model the lead uses, and at what effort, is chosen in Claude Code's own model menu. When quota runs short you can switch to another model at any time and carry on; progress is kept in `STATUS.md`.

### 2. Outside reviewers (optional, but installing at least one is strongly recommended)

| Reviewer | What to install | What it does |
|---|---|---|
| **GPT** | Codex CLI, then run `codex` to sign in | Besides reviewing, it discusses with the lead over several rounds (research question, positioning, theorem design) and derives the theorems independently without seeing our proofs. The discussions are recorded in `reviews/discussions/` |
| **Gemini** | Antigravity CLI, then run `agy` to sign in | Reviews independently; takes no part in discussions |

Once they are installed and signed in, the lead calls them fully automatically. Which model each uses, and how much reasoning effort GPT uses, is chosen on each reviewer's card on the dashboard's Line-up page.

It also works without them: each review request is written to `reviews/outbox/`, you paste it into the matching app, save the answer as a file of the same name under `reviews/inbox/`, and tell the lead "it's there".

**Optional stronger review:** the model available on the command line is not necessarily the strongest. At gate 2 (proofs) and gate 4 (paper), the lead puts one extra request in `reviews/outbox/`. If you wish, paste it into the Gemini app (pick the strongest model) and save the answer to `reviews/inbox/`. Skipping this is fine; the workflow does not wait for it.

> When a sign-in expires: open a terminal and run `codex` or `agy` to sign in again. Type passwords only on the official sign-in page; never give them to any AI.
>
> **Privacy note:** your research idea is unpublished. Consider switching off data options such as "use to improve the model / product" in each vendor's app settings.

### 3. ARS plugin (optional)
With the academic-research-skills plugin installed in Claude Code, the literature review, literature screening, fact-checking and mock peer review steps use it. Without it, the lead skips those steps and says so in its report.

### 4. LaTeX (optional)
If this computer has no LaTeX, upload the `paper/` folder to [overleaf.com](https://www.overleaf.com) to compile the PDF; a free account is enough.

---

## 2. Starting a piece of research (once per new idea)

1. **Fill in `00_idea/idea.md`.** Write freely, in your own language. (The template in the file is in Chinese; you can replace it with your own text.)
2. Open this folder in Claude Code.
3. Type in the chat box:
   ```
   /kickoff
   ```
4. Claude may ask you a few questions first; just answer them. It then searches the literature and stops at **gate 1** to report to you.

---

## 3. Day to day

| What you want | Type |
|---|---|
| Approve the gate and go on to the next stage | `/next` |
| Approve the gate, with a comment | `/next add Adam as a baseline in the experiments` |
| Ask for rework | `/next not approved: the assumption in Theorem 2 is too strong, try dropping bounded gradients` |
| See the current progress | `/status` |
| Have GPT and Gemini review a file | `/cross-review theory/proofs.md proof` |
| Use a particular skill | `/add-skill <its name, a GitHub link, or a one-line description>` |
| Ask the lead to recommend skill loadouts | `/loadout` (you may add a focus, such as `/loadout experiments`) |

You can also just say it in plain words; the lead understands.

### Making another model the lead (experimental)

Click "Make lead" on the dashboard's Line-up page. The dashboard generates the files the new lead needs (`AGENTS.md`, and `.codex/` or `.agents/`) and removes them when you switch back to Claude. Do not edit those files by hand; to change the workflow, still edit `CLAUDE.md`.

| | GPT (Codex CLI) | Gemini (Antigravity CLI) |
|---|---|---|
| How to start it | Open a terminal in the project folder and run `codex` | Open a terminal in the project folder and run `agy` |
| The first time | Trust the project, then type `/hooks` to review and trust the dashboard's recording hooks | Trust the folder when asked |
| Begin | Type `$kickoff` (commands start with `$`: `$next`, `$status`, `$cross-review`) | Type `/kickoff` |
| Reviewers | Claude (co-investigator + reviewer) and Gemini | GPT (co-investigator + reviewer) and Claude |
| Task names on the dashboard | Short English names (Codex encrypts the task description, so the dashboard cannot read it) | As the lead writes them |

Three things differ from having Claude as the lead:
- **A model from the lead's own family is not a reviewer; Claude takes its place.** This needs the Claude Code command-line version; without it, requests are written to `reviews/outbox/` for you to paste into Claude by hand.
- **There is no ARS plugin.** ARS only works inside Claude Code; the lead does those steps itself and says so in its report.
- **Equipping only works for "Personal" and "This project" skills.** An equipped skill is copied to `.agents/skills/` for the new lead; "Plugin" skills depend on Claude Code and cannot be used.

For both of these leads only the individual mechanisms have been tested (reading the rules, sending out team members, recording on the dashboard); neither has yet run a complete research stage.

### Save points: continue after a break, go back after a mistake

The workflow has three layers of save points, all automatic.

| Save point | When it is saved | After a break or a mistake |
|---|---|---|
| Inside an experiment run | Every experiment saves its state every 10 minutes (model, optimizer, random numbers, step) | Run the same command again; it continues from the latest save |
| Each "seed × configuration" | Recorded as each one finishes | A rerun skips the finished ones and only does the rest |
| The whole project | The lead saves one before reporting at each gate and before each rework; you can also click "Save now" on the dashboard's Save points page at any time | Go back to any save point |

**Seeing progress and save points:** the dashboard's Save points page, or run `python tools/savepoint.py runs` (experiment runs) and `python tools/savepoint.py list` (project save points). After a restart, a used-up quota or a dropped session, tell the lead "continue"; it first looks at which experiments were interrupted and then continues from where they were saved.

**Going back to a save point:** tell the lead "go back to the save point before gate 1", or run it yourself:

```bash
python tools/savepoint.py restore <save point id>          # only lists the files that would change; touches nothing
python tools/savepoint.py restore <save point id> --yes    # really restores
```

Before restoring, the current state is saved automatically, so a restore can itself be undone. A restore only puts files back to their saved content and **never deletes a file**. Three kinds of files are left alone by default and are only restored when named with `--only`: this computer's settings (`team.json`, `.claude/`), the workflow's own files (`CLAUDE.md`, `tools/`, `tests/`), and the run records of experiments (each experiment unit's `state.json`, `metrics.jsonl`, `result.json`). The last kind is left alone because a save point holds no model checkpoints, so putting only the records back would no longer match the checkpoints on disk; to redo an experiment, run it again under a new experiment name. An experiment that is running is never changed by a restore.

**A few notes:**
- Each save point is an ordinary zip file in `.savepoints/`; you can open it by double-clicking.
- Save points leave out large files: the virtual environment, downloaded code and models, raw data, checkpoint folders, paper PDFs, weight or array files over 1 MB (`.pt`, `.npz` and the like), and any file over 20 MB. Individual files that were skipped are listed when the save point is made.
- Save points live inside the project folder, so they **do not protect against the whole folder being deleted or a disk failure**. For important moments add `--to` to keep a second copy on a synced or external drive: `python tools/savepoint.py save "before submission" --to D:/backup`.
- When there are many, clean up with `python tools/savepoint.py prune --keep 20 --yes` (without `--yes` it only lists what would be removed; gate save points are never removed).

### Two automatic checks: references and numbers

The two most common hard errors in AI-written papers are references that do not exist and numbers that no experiment produced. Scripts now check both, rather than leaving it to the model's care:

| Check | Command | What it checks | Report |
|---|---|---|---|
| References | `python tools/check_refs.py` | Whether the DOI or arXiv ID of each entry in `paper/references.bib` exists and really belongs to that paper; entries without one are searched for by title | `literature/reference_check.md` |
| Numbers | `python tools/check_claims.py` | Whether each number in the paper that has a decimal point or a percent sign can be found in a file under `experiments/results/` | `reviews/number_check.md` |

The lead runs them before reporting at gates 1, 4 and 5 and attaches the reports; you can also run them yourself at any time. Entries marked as problems must be dealt with before submission.

**What they cannot check:** a passed reference exists and its identifier matches, which does not mean it supports the sentence that cites it. A passed number occurs in the results, which does not mean it is used in the right place; plain integers (seeds, epochs) are not checked. Both still need a reader. The reference check needs the internet: it queries the public interfaces of Crossref, OpenAlex and arXiv, and sends only the identifiers and titles of references.

### The Results page: where the project really stands

Read the dashboard's Results page from top to bottom; it says it all on one page:

| Part | Content |
|---|---|
| Where we stand | One line on where things stand; the lead's advice (keep going / be careful / do not continue), the feasibility, and at which stage this was judged; the next step; what you need to do |
| Line of thinking | How the research plans to go, step by step, and which step it is on; the approaches in use |
| Results by stage | Outputs listed by stage (research question, novelty report, theorems, experiment figures, the paper ...); click a file name to open it on the dashboard |
| Risks | What is still a worry |
| What has been used so far | Tokens used so far, how long subagents ran, how many outside reviews were called, how many hours experiments ran, by stage. Not converted into money |
| Paths that did not work | Dropped approaches and withdrawn outputs, **with the reason they were dropped**, folded away at the bottom and never deleted |

The lead keeps this page up to date (`tools/board.py`, stored in `BOARD.json` in the project): when a new stage starts, at a gate, and when an approach works out or fails. When the page has something new, a small dot appears next to "Results" in the sidebar. The Home page also shows a one-line summary.

Usage is counted from the session records on this computer (those of Claude Code, Codex and Antigravity), for this project only; a part that cannot be read is marked "incomplete". When each stage started is recorded even while the dashboard is closed. You can also run `python tools/ledger.py show` (when nothing has been counted yet, or the last count is more than 5 minutes old, it counts first). The lead also includes the usage in each gate report.

### Gate notifications: no need to keep watching

You are notified when a gate is reached, an experiment finishes or is interrupted, the lead is waiting for your permission, or the lead stops on an error:

- **On the computer**: no setup; a system notification pops up.
- **On the phone** (optional): on the dashboard's Notifications page pick one way to receive them and follow the steps on its card, about 3 minutes: ntfy (free, no account, iPhone and Android), Bark (iPhone), WxPusher (WeChat), a Feishu group bot, or a webhook (WeCom, DingTalk, Slack, Discord). Then click "Send a test message".

**A notification holds only the project name you chose, the stage and what happened**, never research content. The name is "Research project" by default and can be changed on the Notifications page. At gate 2, for example, the notification reads:

> **Research project: gate 2 is waiting for your decision**
> Stage 2 (Theory + experiment plan) has reached gate 2. Go back to Claude Code and read the lead's report: type /next to approve, or type "/next not approved:" followed by what to change.

**A few notes:**
- The secrets for the phone channels are kept on your own computer in `~/.easy-auto-research/notify.json`, **not in the project folder**, and are never uploaded. The team's rules forbid the lead to open it, and the project's permission settings (`deny` in `.claude/settings.json`) also stop Claude from reading that folder. Do not send the secrets to Claude; when notifications do not work, ask the lead to troubleshoot with the two commands below.
- From 23:00 to 08:00 nothing goes to the phone (it is gathered into one message afterwards); you can change or switch off these hours on the Notifications page. At most 20 phone messages a day; after that, notices appear on the computer only. Which events to be told about, and whether to play a sound, are also chosen on that page.
- A notification that cannot be sent never affects the research; the dashboard just says so in one sentence.
- Command line: `python tools/notify.py status` (see the settings), `python tools/notify.py test` (send a test message).

### Want to use a skill? Just tell the lead

When you see a skill you like online (one that draws figures, does statistics, searches literature ...), you do not need to download it from GitHub or work out which folder it goes in. Tell the lead:

```
/add-skill <its name, a GitHub link, or a one-line description>
```

or just say "this skill looks good, I want to use it for my research". The lead sends the skill scout (`skill-scout`), which:

1. finds it on GitHub and downloads it into the quarantine folder `resources/skills_inbox/` (kept out of the public repository). A search by description uses 3 of the 10 searches GitHub allows per minute; after too many searches in a row GitHub holds them back for a while, so wait a minute and try again;
2. runs a machine check: scripts that would run on their own, hooks, suspicious instructions, hidden characters; a skill whose SKILL.md settings at the top cannot be read reliably, or whose name is the same as one of the team's own commands or members (such as `next`), is always marked "cannot install";
3. judges, against your idea and the current stage, whether it fits, which installed skill it duplicates, and which is better;
4. tells you the verdict in plain words and asks you one question: "Install it?"

**It is installed only after you say yes**, by default into the project's `.claude/skills/` (it travels with the project and goes into git), and you can have it put straight into the equipment bar. For a skill with no licence, a non-commercial licence or an unclear one, the lead suggests installing it on this computer only (`--scope personal`), so that it is not passed on if the project is ever made public. The machine check runs again at install time; a skill it marks "cannot install" is never installed. Python packages or other software the skill needs are not installed automatically.

**Recommended loadouts:** type `/loadout` (you may add a focus, such as `/loadout writing`). From your research and the skills you have, the lead drafts up to 3 loadouts and points out which skills do not fit and which overlap; each one keeps the ARS skills the research workflow uses. The loadouts appear on the dashboard's Skills page; click "Use this loadout" to switch to one. Before switching, it lists the skills that will be taken off the equipment bar; skills the research workflow uses that are equipped now stay, as long as there are free slots. Skills in quarantine waiting for your decision are listed on that page too.

### Updating the workflow

**If you installed it as a plugin** (see the README):

1. Type `/easy-research:update` in the research project. It fetches the newest published version from GitHub to compare with (when GitHub cannot be reached, it compares with the plugin's copy on this computer instead and tells you that this may not be the newest), first lists which files it would add or replace, saves a save point, and updates only after you agree. **The research (idea, literature, theory, experiments, paper, reviews, progress, team settings) is never touched**; workflow files you changed yourself are kept as they are, and the new version is put beside them as `<file name>.new` for you to merge if you want.
2. Update the plugin itself too (`/easy-research:new` makes new projects from it). Claude Code does not update this plugin by itself by default: type `/plugin`, select easy-research on the **Installed** tab → **Update now**, or run `claude plugin update easy-research@easy-auto-research` in a terminal; then type `/reload-plugins`. To have it update by itself from now on: `/plugin` → **Marketplaces** tab → select easy-auto-research → turn auto-update on.

**Without the plugin:** run `python tools/update.py --download` in the research project folder (it only lists the plan; add `--yes` to really update). Older projects do not have `tools/update.py` yet; the first time, do this instead: open https://github.com/lijunqian0818-ai/Easy-auto-research , click Code → Download ZIP, unzip it, and run the command below in the research project folder (it also only lists the plan; add `--yes` to really update). After that update the project has `tools/update.py`, and the command above works from then on.

```bash
python "<the unzipped folder>/tools/update.py" --from "<the unzipped folder>" --project .
```

### The team dashboard

The dashboard is a web page that shows live what the team is doing and lets you edit `idea.md` directly.

**Opening it:** run `python tools/dashboard.py --open` in the project folder; your browser opens http://127.0.0.1:8765 . On Windows you can double-click `启动面板.bat`; on macOS / Linux you can run `./start_dashboard.sh`. You can also tell Claude "open the dashboard". Keep that terminal window open while you use the dashboard; closing it stops the dashboard.

**Changing the language:** click `English` / `中文` at the bottom of the left sidebar (at the top in a narrow window). The choice is saved in `team.json`, and the next time the lead starts work it talks to you and writes its reports in the same language. The first time, before you have chosen, the dashboard follows your browser's language and saves it in `team.json`, so notifications and the lead use that language too. The stage table in `STATUS.md` stays in Chinese (the dashboard reads it and shows it translated); the team's rules are in `CLAUDE.md`, with an English translation in `CLAUDE.en.md`.

**What you see:**

| Area | Content |
|---|---|
| Needs you | A gate waiting for your decision, a download list waiting for approval, the Claude window waiting for a permission, and so on |
| Progress | The state of each of the 7 stages, and where the gates are |
| Team | Whether the lead, the 3 subagents, GPT, Gemini and ARS are running or idle, what task each is on, for how long, and its latest action |
| Task log | The latest 30 tasks; open one to see the task and a summary of the result |
| Recently changed files | Which files the team has just written |
| My idea | Three tabs: **My own words** (`00_idea/idea.md`, which you can edit directly; "Save" or Ctrl+S writes the file), **Research question by the lead** (`research_question.md`) and **Target results** (`target_paper.md`). The lead writes the last two and the dashboard only shows them; it tells you when the refined version is newer than your words |

The first three are on the Home page, which also has four summary tiles and the "Before you start" checklist. The task log and recently changed files are on the Activity page, and My idea has its own page. Click a recently changed file, or a file name on the Results page, to open it on the dashboard (text and pictures, read only). The other pages in the left sidebar:

| Page | What you can do |
|---|---|
| Results | One page on where things stand, the line of thinking, the advice, the risks, the results so far and the usage; see "The Results page" above |
| Line-up | Choose the lead (Claude, GPT/Codex or Gemini/Antigravity); switch outside reviewers on or off, and choose each reviewer's model. A model from the lead's own family is automatically not a reviewer |
| Skills | Choose skills like an equipment bar: the 12 slots on top are equipped, the bag below holds every skill installed on this computer. Click "Equip" / "Take off", or drag. Loadouts the lead recommends, skills that do similar things, and new skills in quarantine waiting for your decision are on this page too |
| Save points | See how far each experiment has run and whether it was interrupted; see the project save points and click "Save now" |
| Devices | See this computer's CPU, memory and GPU, plus two cloud options, Colab and Hugging Face Jobs; switch on the ones experiments may use |
| Notifications | Computer and phone notifications on or off, quiet hours, which events, the project name used in messages; set up a phone channel and send a test message; see "Gate notifications" above |

The project switches on the Line-up, Skills, Devices and Notifications pages are saved at once to `team.json` in the project and **apply the next time the lead starts work** (the round in progress is not affected). Switching a reviewer off is strict: calls to it are refused from then on. Skills and devices are rules written for the lead; it follows them, but nothing enforces them technically yet.

**Experiment code language:** on the dashboard you can choose the main language of this project's experiment code (Python, Rust, C++, Julia, R; Python by default). It is saved as `code_language` in `team.json`; a new project can get it straight away with `new_project.py --code-lang rust`. The researcher writes the experiment code in `experiments/src/` in that language; the workflow's own tools stay Python. If you choose a language other than Python and its toolchain (such as Rust's cargo) is not installed on this computer, the dashboard's checklist says which official site to install it from; the team never installs system software itself.

**A few notes:**
- The dashboard refreshes every 2 seconds. It runs only on your own computer; only if you set up phone notifications does it send notices to the service you chose. The only project files it can change are `00_idea/idea.md` and `team.json`; it can also create a save point in `.savepoints/`. The secrets for phone notifications are kept outside the project, in `~/.easy-auto-research/notify.json`.
- Only one dashboard runs per project: starting it again says "already running" and opens it. A dashboard for another project moves to another port by itself (the terminal shows the address).
- After changing the dashboard's code or updating the project, close the terminal window and start the dashboard again to get the new page.
- The dashboard does not record what you type to Claude, nor the contents of files; it only records "who is using which tool on which file". The record is in the `.dashboard/` folder and can be deleted at any time.
- When the lead changes `idea.md` while you are not editing it, the dashboard shows the new text by itself. If you have unsaved edits when the lead changes it, the dashboard tells you under "Needs you" and in the tab title; you can look at the new version, switch to it (your draft is kept and can be brought back with one click), or keep yours and overwrite.
- If you change the idea after research has started, remember to tell Claude "I changed the idea"; finished stages are not redone automatically.

---

## 4. What to look at at the 5 gates

| Gate | What you judge | Files to look at |
|---|---|---|
| 🚦 1 Novelty | Has this idea been done before? Is it worth doing? | `literature/novelty_report.md` |
| 🚦 2 Theory and plan | Do the theorems mean something? Are the assumptions reasonable? Can the experiments show what they should? | `theory/theorems.md`, `reviews/proof_check_*.md`, `experiments/PLAN.md` |
| 🚦 3 Results | Are the results real? Good enough to write up? | `experiments/RESULTS.md`, `experiments/figures/` |
| 🚦 4 First draft | Is the story clear? Are the reviewers' serious problems fixed? | `paper/main.tex`, `reviews/paper_review_*.md` |
| 🚦 5 Before submission | Are all citations real? Does it compile? Is the statement of AI use written? | Everything in `paper/` |

**A tip for gate 1:** Claude generates `literature/deep_research_prompt.md`. Copy the prompt in it into the web versions of **Gemini Deep Research** and **ChatGPT Deep Research**, run each once, save the results as text in the `literature/external/` folder, and tell Claude "I added outside research results, please merge them". With three sources searching, related work is much less likely to be missed.

### Searching for and downloading resources

The team can search arXiv, journal papers from all publishers, GitHub and Hugging Face by itself.

| What | How it is handled |
|---|---|
| Paper PDFs (arXiv, open access) | Downloaded automatically to `literature/pdfs/`; no approval needed |
| Code, models, datasets | First entered in `resources/DOWNLOAD_LIST.md` (purpose, size, licence); you approve them **in one go** at gate 1 or gate 2, after which they are downloaded automatically to `resources/` |
| Papers behind a paywall (most ScienceDirect articles) | Cannot be downloaded automatically. The team first looks for a free version; if there is none, it lists them at the gate and asks you to download them through your university library into `literature/pdfs/` |

Every download is recorded in `resources/MANIFEST.md`. Downloaded third-party code is never run automatically; anything that is to be run is written into the experiment plan for your approval.

---

## 5. What is in this folder

```
CLAUDE.md                the team's rules and workflow (the lead reads it every time; edit it to change the workflow)
CLAUDE.en.md             English translation of CLAUDE.md, for people to read
STATUS.md                progress table and decision log
使用说明.md / GUIDE.en.md  this guide, in Chinese and English
00_idea/idea.md          ← the only file you have to fill in
literature/              literature work (pdfs/ holds full texts)
resources/               downloaded code, models, datasets; DOWNLOAD_LIST.md is the list waiting for your approval; skills_inbox/ is the quarantine for skills not yet installed
theory/                  theorems and proofs
experiments/             experiment code, results, figures
paper/                   the paper (LaTeX)
reviews/                 review comments from GPT / Gemini / ARS (outbox/ for you to paste to Gemini, inbox/ for Gemini's answers)
tools/                   scripts: ask_reviewer.py (outside review), search_resources.py (search), fetch_resource.py (download), dashboard.py (dashboard), i18n.py (the dashboard's English), inventory.py (detects what this computer has), team_config.py (shows the team settings; creates team.json with the defaults if it is missing; change settings on the dashboard), adapt.py (generates files for another lead), savepoint.py (project save points), check_refs.py (reference check), check_claims.py (number provenance), ckpt.py (resumable experiments), board.py (Results page), ledger.py (usage), notify.py (notifications), skills.py (find, check and install skills), update.py (update the workflow)
BOARD.json               the content of the Results page (written by the lead with tools/board.py)
.workflow.json           which version of the workflow this project has (used when updating)
.savepoints/             project save points, one zip each (generated automatically)
team.json                team settings: language, outside reviewers on/off, equipped skills, enabled devices (changed on the dashboard; created the first time the dashboard opens, or by `new_project.py --lang`)
CHANGELOG.md             changes to the workflow itself
启动面板.bat             double-click to open the dashboard (Windows)
.claude/agents/          the team members' roles: literature, research, writing, and the skill scout (edit the matching file to adjust a member's behaviour)
.claude/commands/        the shortcut commands /kickoff /next /status /cross-review /add-skill /loadout
```

---

## 6. Things you must know

1. **AI makes mistakes, especially in mathematical proofs.** A result reviewed by two outside models can still be wrong. Go through the key theorems at least once yourself (or with a teacher or colleague).
2. **Quota.** A full project uses a lot of model quota. When it runs out you can spread the work over several days (progress is in STATUS.md, so you can pick it up at any time) or continue with another model.
3. **Permission prompts.** Calls to the three scripts in `tools/` (outside review, search, download) that start with `python tools/...` are on the allowlist (see `.claude/settings.json`) and do not prompt. Other operations, such as running experiment code, may still prompt; that safety check is kept on purpose.
4. **Academic integrity.** Most conferences and journals require you to disclose AI use. Stage 6 produces a statement of AI use; check it against your target venue's policy before submitting.
5. **Backup and confidentiality.** Use git for versions, or keep the folder in a synced drive. While the idea is unpublished, do not push research content to a public repository.

---

## Frequently asked questions

**Q: How do I know which reviewers can be called automatically right now?**
Tell Claude "check the reviewers", or run this in the project folder yourself:
```bash
python tools/ask_reviewer.py --check
```

**Q: Codex says it is not signed in, or the quota is used up?**
Run `codex` in a terminal and choose "Sign in with ChatGPT" again. If the quota is used up, wait for it to come back; in the meantime Claude uses the ARS plugin's mock review instead and says so in its report.

**Q: What if an experiment needs a GPU?**
The researcher estimates the compute when writing the experiment plan. If your laptop cannot run it, ask Claude to turn the experiment into a notebook that runs on Google Colab.

**Q: I want to switch to another idea?**
Run `python tools/new_project.py <new folder> --lang en`. It creates a new project with the workflow and no research content, set to English (`--lang en`); fill in `00_idea/idea.md` in the new folder, then `/kickoff`. The new folder cannot be inside another research project (or the template).
