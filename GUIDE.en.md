# User guide (for newcomers)

> English translation of [使用说明.md](使用说明.md).

This folder is an "AI research team". One model is the lead (Claude by default). It directs three AI team members (one finds literature, one does the research, one writes the paper) and asks models from other vendors (GPT, Gemini) to act as outside reviewers.
Your role is the **advisor**: you decide at five gates and leave the rest of the work to them.

---

## 1. One-time setup (about 15 minutes)

Open the dashboard (see "The team dashboard"). "Before you start" at the top of the Overview page tells you what is ready and what still needs attention. Each item is explained below.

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

### The team dashboard

The dashboard is a web page that shows live what the team is doing and lets you edit `idea.md` directly.

**Opening it:** run `python tools/dashboard.py --open` in the project folder; your browser opens http://127.0.0.1:8765 . On Windows you can double-click `启动面板.bat`; on macOS / Linux you can run `./start_dashboard.sh`. You can also tell Claude "open the dashboard". Keep that terminal window open while you use the dashboard; closing it stops the dashboard.

**Changing the language:** click `English` / `中文` at the top right. The choice is saved in `team.json`, and the next time the lead starts work it talks to you and writes its reports in the same language. The first time, before you have chosen, the dashboard follows your browser's language. The stage table in `STATUS.md` stays in Chinese (the dashboard reads it and shows it translated); the team's rules are in `CLAUDE.md`, with an English translation in `CLAUDE.en.md`.

**What you see:**

| Area | Content |
|---|---|
| Needs you | A gate waiting for your decision, a download list waiting for approval, the Claude window waiting for a permission, and so on |
| Progress | The state of each of the 7 stages, and where the gates are |
| Team | Whether the lead, the 3 subagents, GPT, Gemini and ARS are running or idle, what task each is on, for how long, and its latest action |
| Task log | The latest 30 tasks; open one to see the task and a summary of the result |
| Recently changed files | Which files the team has just written |
| My idea | Edit `00_idea/idea.md` directly; "Save" or Ctrl+S writes the file |

All of that is on the Overview page. Four more pages at the top decide how the team is set up and show the save points:

| Page | What you can do |
|---|---|
| Line-up | Choose the lead (Claude, GPT/Codex or Gemini/Antigravity); switch outside reviewers on or off, and choose each reviewer's model. A model from the lead's own family is automatically not a reviewer |
| Skills | Choose skills like an equipment bar: the 12 slots on top are equipped, the bag below holds every skill installed on this computer. Click "Equip" / "Take off", or drag |
| Save points | See how far each experiment has run and whether it was interrupted; see the project save points and click "Save now" |
| Devices | See this computer's CPU, memory and GPU, plus two cloud options, Colab and Hugging Face Jobs; switch on the ones experiments may use |

Changes on the Line-up, Skills and Devices pages are saved at once to `team.json` in the project and **apply the next time the lead starts work** (the round in progress is not affected). Switching a reviewer off is strict: calls to it are refused from then on. Skills and devices are rules written for the lead; it follows them, but nothing enforces them technically yet.

**A few notes:**
- The dashboard refreshes every 2 seconds. It runs only on your own computer and does not go online. The only files it can change are `00_idea/idea.md` and `team.json`; it can also create a save point in `.savepoints/`.
- After changing the dashboard's code or updating the project, close the terminal window and start the dashboard again to get the new page.
- The dashboard does not record what you type to Claude, nor the contents of files; it only records "who is using which tool on which file". The record is in the `.dashboard/` folder and can be deleted at any time.
- If Claude changes `idea.md` while you are editing it on the dashboard, the dashboard reports the conflict and lets you choose which version to keep.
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
resources/               downloaded code, models, datasets; DOWNLOAD_LIST.md is the list waiting for your approval
theory/                  theorems and proofs
experiments/             experiment code, results, figures
paper/                   the paper (LaTeX)
reviews/                 review comments from GPT / Gemini / ARS (outbox/ for you to paste to Gemini, inbox/ for Gemini's answers)
tools/                   scripts: ask_reviewer.py (outside review), search_resources.py (search), fetch_resource.py (download), dashboard.py (dashboard), i18n.py (the dashboard's English), inventory.py (detects what this computer has), team_config.py (reads and writes team.json), adapt.py (generates files for another lead), savepoint.py (project save points), check_refs.py (reference check), check_claims.py (number provenance), ckpt.py (resumable experiments)
.savepoints/             project save points, one zip each (generated automatically)
team.json                team settings: language, outside reviewers on/off, equipped skills, enabled devices (changed on the dashboard; created the first time the dashboard opens)
CHANGELOG.md             changes to the workflow itself
启动面板.bat             double-click to open the dashboard (Windows)
.claude/agents/          the roles of the 3 team members (edit the matching file to adjust a member's behaviour)
.claude/commands/        the shortcut commands /kickoff /next /status /cross-review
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
Run `python tools/new_project.py <new folder>`. It creates a new project with the workflow and no research content; fill in `00_idea/idea.md` in the new folder, then `/kickoff`.
