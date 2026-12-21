# Experiment template: a run that can always be continued

Copy this folder to `experiments/src/<your experiment>/`, then edit `train()` in `run.py` and the parameter grid in `main()`.
It needs only the Python standard library; numpy / torch are handled too when they are installed, and it runs without them.

## What each call does

| Call | What it does |
|---|---|
| `ckpt.sweep(exp, grid, seeds, config=...)` | Each "parameter combination × seed" is one unit; gives the units that are **not finished yet**, one by one |
| `with run:` | On an error the unit is marked failed and the error is raised as usual; after Ctrl+C or a power cut it stays running and later shows as "interrupted" |
| `ckpt.seed_everything(seed)` | Fixes the random seed of random (and numpy, torch) |
| `run.resume()` | Returns the state of the newest complete checkpoint (with `step`), or `None` when there is none |
| `ckpt.rng_state()` / `set_rng_state()` | Saves / restores the random state, so a continued run gives exactly the result of an uninterrupted one |
| `run.log(step=..., loss=...)` | Appends one row to `metrics.jsonl`; give every row a `step=` |
| `run.maybe_save(step, lambda: {...})` | Call it at every step: only when a checkpoint is due (by default every 10 minutes, or by step count) is the function run and a checkpoint written; otherwise it only refreshes the heartbeat |
| `run.finish(result)` | Writes `result.json` and marks the unit done; use only what the checkpoint holds (the process may stop after the last checkpoint and before this line) |
| `run.metrics()` | Reads the rows back. Do not read `metrics.jsonl` directly: rows an interrupted attempt logged after its checkpoint are still in the file, and `run.metrics()` drops them by `step` |

Arrays in `state` come back as plain lists (float64); turn them back yourself (`np.asarray(state["x"], dtype=np.float32)`). Arrays and weights are best written as files with `write_files`. With PyTorch:

```python
def files(d):  # model, optimizer and scheduler in one file
    torch.save({"model": model.state_dict(), "optimizer": optimizer.state_dict(),
                "scheduler": scheduler.state_dict()}, d / "ckpt.pt")

epoch, batch = 0, 0
state = run.resume()
if state:
    saved = torch.load(run.checkpoint_dir(state["step"]) / "ckpt.pt", map_location=device, weights_only=True)
    model.load_state_dict(saved["model"])
    optimizer.load_state_dict(saved["optimizer"])
    scheduler.load_state_dict(saved["scheduler"])
    epoch, batch = state["epoch"], state["batch"]  # which epoch, and how many batches of it were read
    ckpt.set_rng_state(state["rng"])
# in the training loop, at every step:
run.maybe_save(step, lambda: {"epoch": epoch, "batch": batch, "rng": ckpt.rng_state()}, write_files=files)
```

Whatever is not saved (a mixed-precision GradScaler, EMA weights, random generators you made yourself, ...) starts from scratch after a resume, and the result is no longer the same as an uninterrupted run.

## How to continue after an interruption

**Run the same command again.** Finished units are skipped; unfinished ones go on from their newest complete checkpoint. Try it:

```bash
python experiments/src/_template/run.py --exp demo --crash-at 170   # stops with an error at step 170
python experiments/src/_template/run.py --exp demo                  # goes on from the checkpoint at step 150 and finishes
python experiments/src/_template/run.py --exp demo                  # once more: nothing left to do
```

Changing a setting that affects the result (such as `--steps`) gives new units, never mixed with the old results. Arguments only for testing (`--crash-at`, `--slow`) are left out by `drop_flags`, so the command `savepoint.py runs` shows does not have them.
If you are told "the config has changed", use another experiment or unit name, or delete that unit's folder.

Several copies of the same command can run at once (for example in two terminals): each unit is run by one process at a time, and the others get `ckpt.Busy` for it;
the template prints "skipped" and takes the next unit. When a process ends (also when it is killed or the power goes), its unit can be continued again.
The empty file `.lock` in the unit's folder is what does this: leave it alone, and do not delete it while the experiment runs.

Checkpointing only removes folders it made itself (`step_` plus 8 digits, and temporary folders starting with `.tmp_` / `.old_`); other files you put next to them are not touched.
On Windows a whole path can be about 260 characters at most: when the project sits too deep or the experiment name is too long, checkpoints cannot be written (you get a warning). Move the project to a shorter path.

## How to see progress

- `python tools/savepoint.py runs`: lists whether each unit is done, running, interrupted or failed, and how far it got.
- The dashboard (`python tools/dashboard.py`, http://127.0.0.1:8765) shows it too.
- An experiment counts as done when running its command again says there is nothing left to run: `runs` only lists units that have started, not those that have not.
- The raw files are in `experiments/results/<experiment>/<unit>/`: `state.json`, `metrics.jsonl`, `result.json`, `checkpoints/`.
- When the experiment code is not Python (`code_language` in `team.json`), start each unit with `python tools/ckpt.py run <experiment> <unit> -- <command>`: it resumes and shows up here just the same; the conventions are in `python tools/ckpt.py run --help`.

Messages from `run.py` and `tools/ckpt.py` follow the language in `team.json`.
