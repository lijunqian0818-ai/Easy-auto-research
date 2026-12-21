# Easy-auto-research

[中文](README.md) | English

A multi-agent research workflow. One model leads a small team (a literature scout, a researcher and a writer), models from other vendors review the work independently, and the team takes an idea towards a paper with both theory and experiments. You decide at five gates.

<p align="center"><img src="https://raw.githubusercontent.com/lijunqian0818-ai/Easy-auto-research/main/docs/demo.webp" alt="Dashboard demo: Home, Results, My idea, choosing the experiment language, switching the language" width="800"></p>
<p align="center">The dashboard in 15 seconds (a demo project) · <a href="https://github.com/lijunqian0818-ai/Easy-auto-research/raw/main/docs/demo.mp4">download the full-quality video (MP4, 3 MB)</a></p>

> This is an early version, aimed at optimization × AI research. The dashboard works in Chinese and English. The lead talks to you in the language you choose. The rules the team follows are in `CLAUDE.md` (Chinese); [CLAUDE.en.md](CLAUDE.en.md) is an English translation for you to read, and [GUIDE.en.md](GUIDE.en.md) is the detailed user guide. The workflow is most complete with Claude as the lead. GPT (Codex) or Gemini (Antigravity) as the lead is experimental: each mechanism was tested, but no full research stage has been run with them.

## What it does

- **Six stages, five gates**: clarify the idea → literature and novelty → theory and experiment plan → experiments → writing → review and final version. At each gate the team stops and waits for your decision.
- **Cross-model review**: proofs, novelty claims and the paper are reviewed independently by models from other vendors. A model from the lead's own family cannot be a reviewer.
- **Automatic checks of references and numbers**: scripts verify that each reference exists and that its identifier matches, and that the numbers in the paper come from results files. This does not rely on the model's care.
- **Save points at several levels**: experiments save themselves every 10 minutes and continue when you run the same command again; the whole project is saved before every gate and can be rolled back at any time.
- **Results page**: one plain line that tells you where the project stands, the line of thinking, whether to keep going or not, the risks and feasibility, the results so far, and how many tokens and how much compute were spent; approaches that did not work are folded away with the reason.
- **Gate notifications**: when a gate is waiting, an experiment finishes or is interrupted, or the lead needs your permission, a notification appears on your computer and, if you like, on your phone (ntfy, Bark, WeChat, Feishu and others). It holds only the project nickname, the stage and the event, never research content.
- **Install a skill by asking**: tell the lead "this skill looks good, I want to use it for my research"; it finds it on GitHub, puts it in quarantine for a safety check, judges whether it suits this idea and whether it duplicates what you have, and installs it only after you agree. It can also recommend loadouts from the skills you have.
- **Local dashboard**: watch what each member is doing, set up the team on a few pages and look at the save points:
  - Line-up: choose the lead (Claude, GPT or Gemini), switch outside reviewers on or off, pick each reviewer's model;
  - Skills: choose which skills the lead may call, like an equipment bar in a game;
  - Devices: see this computer's CPU, memory, GPU and the cloud options, and decide which ones experiments may use.

## What you need

- Python 3.10 or newer (the dashboard and tools use only the standard library; running the tests needs 3.11 or newer).
- [Claude Code](https://claude.com/claude-code) (desktop app or command line) as the lead.
- On Windows, the plugin route also needs [Git for Windows](https://git-scm.com/download/win) (Claude Code uses it to download the plugin). Downloading directly works without Git.
- Optional: Codex CLI (GPT) and Antigravity CLI (Gemini) as outside reviewers. Without them, each review request is written to a file for you to paste into the matching app.
- Optional: the academic-research-skills plugin for Claude Code, used for literature review, screening, fact-checking and mock peer review.

## Getting started

**Easiest: download the installer (no terminal needed).** From the [Releases page](https://github.com/lijunqian0818-ai/Easy-auto-research/releases/latest), download:

- **Windows**: `EasyAutoResearch-Setup-<version>.exe`, double-click to install (no administrator rights needed). **Easy Auto Research** then appears on the desktop and in the Start menu. The installer is not paid-signed, so the first time Windows may say "Windows protected your PC": click **More info** → **Run anyway**. If Windows 11 says "Smart App Control blocked…" and there is no **Run anyway** button, download `EasyAutoResearch-<version>-windows-portable.zip` (no install) instead: right-click → **Extract All**, open the extracted folder and double-click **Easy Auto Research.exe**. If that is blocked too, use "install as a Claude Code plugin" below.
- **macOS**: on Apple silicon (M1 and later) download `EasyAutoResearch-<version>-macos-arm64.dmg`; on an Intel Mac, `-macos-intel.dmg` (not sure? Apple menu → **About This Mac**, look at "Chip" or "Processor"). Open it and drag the app into Applications. The app is not paid-signed, so the first time macOS refuses to open it (click **Done**). Then open **System Settings** → **Privacy & Security**, scroll down to Security, click **Open Anyway**, enter your Mac password, and click **Open Anyway** again. After that it opens normally.

In the app:

1. **Before you start**: the app checks whether this computer has Python, Git and Claude Code. For a missing one, click **Install**: a window opens and installs it from its official source (winget and Claude's official install script on Windows; Apple's command line tools, Homebrew and Claude's official install script on macOS). You can watch every step, and any terms are confirmed by you in that window. Then click **Check again**.
2. **New research project**: give it a name and a place, optionally write down your idea, and click **Create project**.
3. If you wrote an idea, click **Start the research**: Claude Code opens and `/kickoff` is typed for you. If not, click **Open in Claude Code**, write `00_idea/idea.md` first (the dashboard can edit it too), then type `/kickoff`. The first time, Claude Code asks you to sign in and to trust the folder. Claude Code needs a paid Claude plan (such as Pro or Max) or a Console (API) account; the free plan does not include it. You can also use the Claude desktop app: open the project folder in its Code tab.
4. Later, under **My projects**, use **Open dashboard**, **Open in Claude Code** and **Open folder** at any time. A newer app carries a newer workflow: **Update workflow** shows a preview, then replaces the project's rules and tools and leaves your research alone.

**Or install it as a Claude Code plugin (no GitHub knowledge needed).** In Claude Code, type:

```
/plugin marketplace add lijunqian0818-ai/Easy-auto-research
/plugin install easy-research@easy-auto-research
/easy-research:new
```

The last command creates a research project folder and tells you what to do next: open that folder in Claude Code, write your idea, type `/kickoff`. The new project is set to the language you wrote to it in (English or Chinese). To change it, open the dashboard and click **English** / **中文** at the bottom of the sidebar; the lead then talks to you in that language too.

If something goes wrong:

- The first command says `git` is not found (`'git' not found`): install [Git for Windows](https://git-scm.com/download/win), quit Claude Code completely, open it again and type the command again.
- Typing these commands in the desktop app does nothing: click **+** next to the prompt box → **Add plugins** (or **Plugins** → **Browse plugins**) to open the plugin browser and install from there; or run `claude plugin marketplace add lijunqian0818-ai/Easy-auto-research` and `claude plugin install easy-research@easy-auto-research` once in a terminal (on one computer, plugins installed in the terminal and in the desktop app are shared).
- After installing, `/easy-research:new` is not listed when you type `/`: type `/reload-plugins`, or start a new session.

**Updating later:** type `/easy-research:update` inside the project. It compares with the newest version published on GitHub, first lists the files it would change and makes a save point, and only updates after you agree; your research is never touched. Claude Code does not update the plugin itself by default: type `/plugin`, select easy-research on the **Installed** tab → **Update now** (or run `claude plugin update easy-research@easy-auto-research` in a terminal), then type `/reload-plugins`. To have it update by itself from now on: `/plugin` → **Marketplaces** tab → select easy-auto-research → turn auto-update on.

**Or download it directly:**

1. Download: on this repository's GitHub page, click the green **Code** button → **Download ZIP**, and unzip it (or `git clone` it, if you use git). The unzipped folder is the template. It is public, so do not do your research in it.
2. Open a terminal in that folder (Windows: open the folder in File Explorer, right-click an empty spot → **Open in Terminal**, or on Windows 10 Shift + right-click → **Open PowerShell window here**. If unzipping made a folder inside a folder of the same name, go into the one where you can see the `tools` folder; macOS / Linux: open a terminal and `cd` into the folder), and run:
   ```
   python tools/new_project.py ../my-research --lang en
   ```
   This makes your own research project folder, `my-research`, **next to** the template folder (`../` means "one level up", so the two folders sit side by side). `--lang en` makes it an English project from the start. Keep unpublished ideas only here. To write the experiment code in Rust, C++, Julia or R, add `--code-lang rust` (or `cpp`, `julia`, `r`; the default is Python); it can be changed later on the dashboard.
3. Open the new `my-research` folder with Claude Code.
4. To see the dashboard: in `my-research`, double-click `启动面板.bat` (Windows), or in a terminal there run `./start_dashboard.sh` (macOS / Linux) or `python tools/dashboard.py --open`. Click **English** / **中文** at the bottom of the sidebar to change the language; the lead then talks to you in that language too.
5. Write your idea in `00_idea/idea.md` (or on the dashboard's "My idea" page, then save).
6. Type `/kickoff` to Claude.

"Before you start" on the dashboard's Home page lists what is still missing.

## Folders

| Where | What |
|---|---|
| `CLAUDE.md` | The team's rules and the workflow; the single source ([English translation](CLAUDE.en.md)) |
| `.claude/` | The team members' roles, the shortcut commands, the dashboard's recording hooks |
| `tools/` | Dashboard, outside review, search, download, machine inventory, the generator for other leads, new-project script |
| `tests/` | This template's own automated tests: `python -m unittest discover -s tests` (new research projects do not get it) |
| `team.json` | Team settings (including the experiment code language, `code_language`), created the first time the dashboard opens (or by `new_project.py --lang` / `--code-lang`) and written by the dashboard (not committed) |
| `00_idea/` `literature/` `theory/` `experiments/` `paper/` `reviews/` | What each research stage produces |

## Things you must know

- AI makes mistakes, especially in mathematical proofs. A result reviewed by several models can still be wrong; check the key conclusions yourself.
- Most conferences and journals require you to disclose AI use. Check your target venue's policy before submitting.
- A full project uses a lot of model quota.

## License

[Apache-2.0](LICENSE)
