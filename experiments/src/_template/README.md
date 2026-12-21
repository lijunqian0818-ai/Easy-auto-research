# 实验模板：随时能接着跑

把这个文件夹复制成 `experiments/src/<你的实验名>/`，改 `run.py` 里的 `train()` 和 `main()` 里的参数网格。（English: [README.en.md](README.en.md)）
只用 Python 标准库；numpy / torch 装了就会一起处理，没装也能跑。

## 每个调用做什么

| 调用 | 作用 |
|---|---|
| `ckpt.sweep(exp, grid, seeds, config=...)` | 每个"参数组合 × 种子"是一个单元，逐个给出**还没做完**的单元 |
| `with run:` | 出错时把这个单元记为 failed 并照常报错；Ctrl+C 或断电则保持 running，之后显示为"中断" |
| `ckpt.seed_everything(seed)` | 固定 random（以及 numpy、torch）的随机种子 |
| `run.resume()` | 有完整存档就返回当时的状态（含 `step`），没有就返回 `None` |
| `ckpt.rng_state()` / `set_rng_state()` | 保存 / 恢复随机数状态，接着跑的结果才会和一口气跑完的一模一样 |
| `run.log(step=..., loss=...)` | 往 `metrics.jsonl` 追加一行；每行都带上 `step=` |
| `run.maybe_save(step, lambda: {...})` | 每一步都调用：到时间（默认每 10 分钟）或到步数才执行函数并存档，平时只更新心跳 |
| `run.finish(result)` | 写 `result.json`，把单元标记为完成；只用存档里有的量（进程可能停在最后一次存档之后、这一行之前） |
| `run.metrics()` | 读回记录。不要直接读 `metrics.jsonl`：中断那次在存档之后多记的行还在文件里，`run.metrics()` 按 `step` 去掉它们 |

放进 `state` 的数组读回来是普通列表（float64），要自己转回去（`np.asarray(state["x"], dtype=np.float32)`）；数组和权重最好用 `write_files` 写成文件。PyTorch 的写法：

```python
def files(d):  # 模型、优化器、调度器写进同一个文件
    torch.save({"model": model.state_dict(), "optimizer": optimizer.state_dict(),
                "scheduler": scheduler.state_dict()}, d / "ckpt.pt")

epoch, batch = 0, 0
state = run.resume()
if state:
    saved = torch.load(run.checkpoint_dir(state["step"]) / "ckpt.pt", map_location=device, weights_only=True)
    model.load_state_dict(saved["model"])
    optimizer.load_state_dict(saved["optimizer"])
    scheduler.load_state_dict(saved["scheduler"])
    epoch, batch = state["epoch"], state["batch"]  # 第几轮、这一轮的数据读到第几批
    ckpt.set_rng_state(state["rng"])
# 训练循环里，每一步：
run.maybe_save(step, lambda: {"epoch": epoch, "batch": batch, "rng": ckpt.rng_state()}, write_files=files)
```

没存进去的东西（混合精度的 GradScaler、EMA 权重、自己创建的随机数生成器等）恢复后会从头开始，结果就和一口气跑完的不一样。

## 中断之后怎么继续

**把同一条命令再运行一次。** 做完的单元跳过，没做完的从最近的完整存档继续。试一下：

```bash
python experiments/src/_template/run.py --exp demo --crash-at 170   # 在第 170 步报错退出
python experiments/src/_template/run.py --exp demo                  # 从第 150 步的存档继续，跑完全部
python experiments/src/_template/run.py --exp demo                  # 再跑一次：没有要做的
```

改了会影响结果的设置（如 `--steps`）会得到新的单元，不会和旧结果混在一起。只用于测试的参数（`--crash-at`、`--slow`）由 `drop_flags` 排除，`savepoint.py runs` 给出的命令里不会有它们。
如果提示"配置变了"，换一个实验名或单元名，或者删掉那个单元文件夹。

同一条命令可以同时开几份（比如开两个终端）：每个单元同一时间只会由一个进程跑，别的进程碰到它会得到 `ckpt.Busy`，
模板的做法是打印"跳过"然后去跑下一个单元。进程结束（包括被强行关掉、断电）后，这个单元自动可以再被接着跑。
单元文件夹里的空文件 `.lock` 就是做这件事用的，不用管它，也不要在实验运行时删它。

存档只删它自己建的文件夹（`step_` 加 8 位数字、以及 `.tmp_` / `.old_` 开头的临时文件夹）；你放在旁边的其它文件不会被动。
Windows 上整条路径最多约 260 个字符：项目放得太深或实验名太长时存档会写不成（会有警告），把项目挪到短一点的路径即可。

## 怎么看进度

- `python tools/savepoint.py runs`：列出每个单元是完成、运行中、中断还是失败，以及跑到第几步。
- 面板（`python tools/dashboard.py`，http://127.0.0.1:8765）里也能看到。
- 一个实验算做完，要以"再运行一次它的命令，提示没有要跑的"为准：`runs` 只能列出开始过的单元，还没开始的它看不到。
- 原始文件在 `experiments/results/<实验名>/<单元名>/`：`state.json`、`metrics.jsonl`、`result.json`、`checkpoints/`。
- 实验代码不是 Python 时（`team.json` 的 `code_language`），每个单元用 `python tools/ckpt.py run <实验名> <单元名> -- <命令>` 启动，同样能续跑、能在这里看到；约定见 `python tools/ckpt.py run --help`。
