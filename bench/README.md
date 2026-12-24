# Benchmarks

[REPORT.md](REPORT.md) is the write-up: whether delegating saves Claude tokens (only on big files, and at a cost in accuracy), and what a local model on a 16 GB card is and isn't good for, across models, thinking, temperature and context size.

There are two main parts.

`homerig benchmark` runs five tasks with planted answers on your GPU, through the same code path Claude Code uses, and saves a JSON report. It needs no Claude account. This is the one to run if you're reporting how a GPU performs.

`bench/compare.py` runs the same tasks through Claude Code three ways (alone, with houtini-lm straight to Ollama, with homerig) and records Claude's token use, turns, time and score. It uses your Claude subscription, one headless session per task per configuration.

## The tasks

| Task | What's planted | Scored on |
|---|---|---|
| log | 3 problems (6, 3 and 1 occurrences) among 380 lines, plus a WARN and an INFO line that look like errors | each problem found, its count, its first line |
| bugs | 3 bugs in 7 small functions with docstrings | bugs named, minus correct functions flagged |
| arch | 8 modules with known imports, plus an import in a comment and one in a string | F1 of the import edges |
| tests | pytest output with 2 failures, 211 passes and a skip | test names and the source file:line of each fault |
| doc | 5 facts in a long design doc, plus an outdated draft that contradicts two of them | facts answered correctly |

Fixtures come from fixed seeds, so everyone gets identical files. At the default size each fits an 8B model's 12k context with room to answer; `--scale 4` makes them four times bigger, to see how truncation is reported.

## Running

```
homerig benchmark                    # all tasks once
homerig benchmark --repeat 3         # medians are more useful than single runs
homerig benchmark --tasks log tests
```

Run it with the GPU idle, then again with a game running and `gpu.policy` set to `balanced` (with the default `gaming_first`, homerig refuses work while a game runs, which is the point, but there's nothing to measure).

```
python bench/compare.py --configs A C --model sonnet
python bench/compare.py --tasks log --repeat 3
```

## Measuring the effect on a game

Not automated. Use [PresentMon](https://github.com/GameTechDev/PresentMon) or [CapFrameX](https://www.capframex.com/) and record the same 60 seconds of gameplay (a fixed spot, standing still) three ways: homerig stopped, homerig idle with a model loaded, and `homerig benchmark --repeat 3` running. Report average FPS and 1% lows for each. With `gaming_first` the third case should match the first, because homerig refuses the work.

## Results so far

These are the first runs, before the changes REPORT.md led to (thinking on, temperature 0.2, a 32k context, standard models for work).

After those changes, on the same machine with no game running, `homerig benchmark` with qwen3:14b scored 1.00 on all five tasks in 48 seconds in total (24 December 2026, one run). The older runs below used the abliterated 8B with thinking off.

RTX 4080 Super 16 GB, Ryzen 7 9800X3D, Windows 11, 23 December 2026. World of Warcraft was running, `gpu.policy` balanced, so homerig used `huihui_ai/qwen3-abliterated:8b`. Three repeats, medians:

| Task | Score | Time | Tokens read | Speed |
|---|---|---|---|---|
| log | 0.56 | 1.7 s | 6,146 | 44 tok/s |
| bugs | 0.56 | 2.6 s | 502 | 51 tok/s |
| arch | 1.00 | 1.5 s | 1,091 | 50 tok/s |
| tests | 1.00 | 2.1 s | 3,651 | 50 tok/s |
| doc | 1.00 | 2.8 s | 3,888 | 48 tok/s |

The 8B finds every planted log problem but miscounts two of them, and flags one correct function in the bugs task.

Claude Code comparison, same day, Claude Sonnet, one run per task: Claude alone scored 1.00 on all five tasks with a mean of 16,802 input tokens. With homerig connected it scored 1.00 with 16,918, and it didn't call homerig once. At these sizes Claude reads or greps the files itself, which is the right call. Delegation can only pay off on inputs too big to read cheaply, and those don't fit in a 12k local context yet. That's the next thing to measure.
