#!/usr/bin/env python3
"""Template for an experiment that can always be continued. Copy this folder and edit train().

Noisy gradient descent on a small quadratic, 2 learning rates x 3 seeds, pure Python.

    python experiments/src/_template/run.py                  # run every unit that is not finished
    python experiments/src/_template/run.py                  # again: nothing left to do
    python experiments/src/_template/run.py --exp demo2 --crash-at 170   # stop with an error at step 170
    python experiments/src/_template/run.py --exp demo2      # continues from the checkpoint at step 150

Results go to experiments/results/<exp>/<unit>/ (see tools/ckpt.py). Messages follow the language
in team.json (ckpt.lang()); copy the TEXT table below along with the rest.
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

# tools/ is not a package; find it from this file's own location so the script runs from any folder
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import ckpt  # noqa: E402

CURVATURE = [1.0, 2.0, 4.0, 8.0]  # f(x) = 0.5 * sum(a_i * x_i^2)
NOISE = 0.05
SAVE_EVERY = 50  # steps; a real experiment would rather keep the default of every 10 minutes
# Arguments only for trying things out: left out of the command recorded for continuing a unit
# (flag -> how many values follow it), so "python tools/savepoint.py runs" shows the plain command.
TEST_ONLY = {"--crash-at": 1, "--slow": 0}

TEXT = {
    "zh": {"resumed": "  从第 {step} 步的存档继续", "crash": "--crash-at {step}：按要求在这一步中断",
           "running": "运行 {name}", "skipped": "  跳过：{why}",
           "interrupted": "已中断。再运行同一条命令，会从最近的存档继续。", "refused": "无法继续：{why}",
           "done_skipped": "完成了 {n} 个单元；另有 {skipped} 个正由别的进程运行，已跳过。",
           "done": "完成了 {n} 个单元。", "nothing": "所有单元都已完成，没有要跑的。"},
    "en": {"resumed": "  going on from the checkpoint at step {step}", "crash": "--crash-at {step}: stopped at this step as asked",
           "running": "Running {name}", "skipped": "  skipped: {why}",
           "interrupted": "Interrupted. Run the same command again to go on from the newest checkpoint.",
           "refused": "Cannot go on: {why}",
           "done_skipped": "Finished {n} units; {skipped} more are being run by another process and were skipped.",
           "done": "Finished {n} units.", "nothing": "All units are finished; there is nothing left to run."},
}
T = TEXT[ckpt.lang()]


def loss_of(x: list[float]) -> float:
    return 0.5 * sum(a * xi * xi for a, xi in zip(CURVATURE, x))


def train(run: ckpt.Run, steps: int, crash_at: int | None, slow: float) -> None:
    lr = run.config["lr"]
    ckpt.seed_everything(run.config["seed"])
    x, start = [random.uniform(-1, 1) for _ in CURVATURE], 0

    state = run.resume()  # None on a fresh start
    if state:
        x, start = state["x"], state["step"]
        ckpt.set_rng_state(state["rng"])  # so the noise continues exactly where it stopped
        print(T["resumed"].format(step=start))

    for step in range(start + 1, steps + 1):
        if step == crash_at:
            raise RuntimeError(T["crash"].format(step=crash_at))
        grad = [a * xi + NOISE * random.gauss(0, 1) for a, xi in zip(CURVATURE, x)]
        x = [xi - lr * g for xi, g in zip(x, grad)]
        run.log(step=step, loss=loss_of(x))
        # Everything needed to continue AND to finish goes into the state: parameters, random state (the
        # step is added for you). Passed as a function, so it is only collected when a checkpoint is written.
        run.maybe_save(step, lambda: {"x": x, "rng": ckpt.rng_state()})
        if slow:
            time.sleep(slow)

    # Uses only what the checkpoint holds (x): if the process died after the last checkpoint and before
    # this line, the loop above does not run again and anything assigned only inside it would not exist.
    run.finish({"final_loss": loss_of(x), "x": x, "steps": steps})


def main() -> int:
    # allow_abbrev=False: "--crash 20" must not count as --crash-at, or the resume command would keep it
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("--exp", default="template_demo", help="experiment name = folder under experiments/results/")
    parser.add_argument("--steps", type=int, default=300)
    parser.add_argument("--crash-at", type=int, default=None, help="raise an error at this step, to try out resuming")
    parser.add_argument("--slow", action="store_true", help="sleep 20 ms per step, to watch the progress")
    args = parser.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    # Settings that change the result belong in the config (here: steps); --crash-at and --slow do not,
    # and they are left out of the command recorded for continuing (drop_flags).
    runs = ckpt.sweep(args.exp, {"lr": [0.1, 0.02]}, seeds=[0, 1, 2], config={"steps": args.steps},
                      total=args.steps, every_steps=SAVE_EVERY, drop_flags=TEST_ONLY)
    count = skipped = 0
    try:
        for run in runs:
            print(T["running"].format(name=f"{run.exp}/{run.unit}"))
            try:
                with run:  # an error marks the unit as failed and is raised again; the next start resumes it
                    train(run, args.steps, args.crash_at, 0.02 if args.slow else 0.0)
            except ckpt.Busy as busy:  # another copy of this command is on that unit: take the next one
                print(T["skipped"].format(why=busy))
                skipped += 1
                continue
            count += 1
    except KeyboardInterrupt:
        print(T["interrupted"], file=sys.stderr)
        return 130
    except ckpt.Refused as problem:  # changed config or unusable name: the message says what to do
        print(T["refused"].format(why=problem), file=sys.stderr)
        return 2
    if skipped:
        print(T["done_skipped"].format(n=count, skipped=skipped))
    else:
        print(T["done"].format(n=count) if count else T["nothing"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
