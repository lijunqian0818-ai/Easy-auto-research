# Easy-auto-research

[中文](README.md) | English

A multi-agent research workflow. One model leads a small team (a literature scout, a researcher and a writer), models from other vendors review the work independently, and the team takes an idea towards a paper with both theory and experiments. You decide at five gates.

> This is an early version, aimed at optimization × AI research. The dashboard works in Chinese and English. The lead talks to you in the language you choose. The rules the team follows are in `CLAUDE.md` (Chinese); [CLAUDE.en.md](CLAUDE.en.md) is an English translation for you to read, and [GUIDE.en.md](GUIDE.en.md) is the detailed user guide. The workflow is most complete with Claude as the lead. GPT (Codex) or Gemini (Antigravity) as the lead is experimental: each mechanism was tested, but no full research stage has been run with them.

## What it does

- **Six stages, five gates**: clarify the idea → literature and novelty → theory and experiment plan → experiments → writing → review and final version. At each gate the team stops and waits for your decision.
- **Cross-model review**: proofs, novelty claims and the paper are reviewed independently by models from other vendors. A model from the lead's own family cannot be a reviewer.
- **Automatic checks of references and numbers**: scripts verify that each reference exists and that its identifier matches, and that the numbers in the paper come from results files. This does not rely on the model's care.
- **Save points at several levels**: experiments save themselves every 10 minutes and continue when you run the same command again; the whole project is saved before every gate and can be rolled back at any time.
- **Local dashboard**: watch what each member is doing, and set up the team on three pages:
  - Line-up: choose the lead (Claude, GPT or Gemini), switch outside reviewers on or off, pick each reviewer's model;
  - Skills: choose which skills the lead may call, like an equipment bar in a game;
  - Devices: see this computer's CPU, memory, GPU and the cloud options, and decide which ones experiments may use.

## What you need

- Python 3.10 or newer (the dashboard and tools use only the standard library; running the tests needs 3.11 or newer).
- [Claude Code](https://claude.com/claude-code) (desktop app or command line) as the lead.
- Optional: Codex CLI (GPT) and Antigravity CLI (Gemini) as outside reviewers. Without them, each review request is written to a file for you to paste into the matching app.
- Optional: the academic-research-skills plugin for Claude Code, used for literature review, screening, fact-checking and mock peer review.

## Getting started

1. Download or clone this repository and open the folder with Claude Code.
2. Start the dashboard: `python tools/dashboard.py --open` (on Windows you can double-click `启动面板.bat`; on macOS / Linux run `./start_dashboard.sh`).
3. Click **English** at the top right. This also tells the lead to talk to you in English.
4. Write your idea under "My idea" on the Overview page and save it (it is stored in `00_idea/idea.md`).
5. Type `/kickoff` to Claude.

"Before you start" at the top of the Overview page lists what is still missing.

This repository is a template. For your own research, create a separate project folder first, so that unpublished ideas never end up in a public repository:

```
python tools/new_project.py ../my-research
```

## Folders

| Where | What |
|---|---|
| `CLAUDE.md` | The team's rules and the workflow; the single source ([English translation](CLAUDE.en.md)) |
| `.claude/` | The three team members' roles, the shortcut commands, the dashboard's recording hooks |
| `tools/` | Dashboard, outside review, search, download, machine inventory, the generator for other leads, new-project script |
| `tests/` | Automated tests for the tools: `python -m unittest discover -s tests` |
| `team.json` | Team settings, created the first time the dashboard opens and written by it (not committed) |
| `00_idea/` `literature/` `theory/` `experiments/` `paper/` `reviews/` | What each research stage produces |

## Things you must know

- AI makes mistakes, especially in mathematical proofs. A result reviewed by several models can still be wrong; check the key conclusions yourself.
- Most conferences and journals require you to disclose AI use. Check your target venue's policy before submitting.
- A full project uses a lot of model quota.

## License

[Apache-2.0](LICENSE)
