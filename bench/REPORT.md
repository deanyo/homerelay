# What a local model on a gaming GPU is good for

This is the write-up of two investigations, run on 23 and 24 December 2026 on one machine: an RTX 4080 Super (16 GB), a Ryzen 7 9800X3D, 32 GB of RAM, Windows 11 and Ollama 0.40.25. No game was running. The runs this report quotes are in [report-data/](report-data/), with answers about a private dataset removed, and every script is in this folder.

The first investigation asked whether sending work from Claude Code to a local model saves Claude tokens. It didn't. The second asked why the local model looked so weak in the first, and found that most of the weakness came from how homerig was calling it. After fixing that, delegating on big files did save tokens, at a cost in accuracy and time.

## Does delegating save Claude tokens?

Not at first. Claude Code (Sonnet) ran four tasks with planted answers: labelling 42 bug reports by cause (triage), finding the 6 duplicate pairs among them (dupes), finding 12 planted contradictions in a game's item list (items), and finding the problems in a 380-line log (log). Each ran under four setups, twice: Claude alone (A), Claude with homerig available (B), Claude told to use homerig first (C), and Claude told to use houtini-lm first (D).

| task | A or B: Claude decides | C: told to use homerig | D: told to use houtini-lm |
|---|---|---|---|
| triage | 0.96 | 0.93 | 0.12 |
| dupes | 1.00 | 1.00 | 1.00 |
| items | 0.92 | 0.83 | 0.92 |
| log | 1.00 | 0.78 | 1.00 |

With homerig available, Claude never used it (0 of 8 runs) and its results matched Claude alone. Told to use it, Claude read the files again afterwards in most runs, so it spent the same or more tokens and took 2 to 4 times as long. In D, Claude trusted the local answer on triage without checking and scored 0.12. Having homerig's tools loaded costs about 465 tokens per session, against about 6,300 for houtini-lm's.

At the time, the local model scored badly on its own: on the same tasks the abliterated Qwen3 14B scored 0.84 on triage and 0 on both dupes and items. That raised the second question.

## Was the local model weak, or was homerig holding it back?

Mostly homerig. `bench/models.py` sends each task straight to Ollama with exactly the prompt `local_task` builds, and varies the model, thinking and context size. Three things turned out to matter.

### Thinking was switched off

homerig sent `think: false` on every request, so Qwen3 answered without reasoning first. Turning thinking on, three runs each, Qwen3 14B (standard build), mean scores:

| task | thinking off | thinking on | Claude |
|---|---|---|---|
| bugs (3 seeded in 7 functions) | 0.33 | 0.78 | |
| dupes | 0.14 | 0.87 | 1.00 |
| extract (5 fields from 30 emails) | 0.89 | 0.92 | 1.00 |
| triage | 0.93 | 0.94 | 0.95 |
| codegen (8 functions, hidden tests) | 0.75 | 0.92 | 1.00 |

The cost is time. Answers that took 2 to 18 seconds took 10 to 130 seconds with thinking. Thinking also has a failure mode: on a big open-ended task (the whole 19,800-token item list) the model thought until it ran out of tokens and never answered.

### The abliterated build scores lower

Abliterated models have their refusals removed, and it costs accuracy. Single runs, 14B, thinking off and on:

| task | standard, off | standard, on | abliterated, off | abliterated, on |
|---|---|---|---|---|
| log | 1.00 | 1.00 | 0.78 | 0.89 |
| triage | 0.93 | 0.93 | 0.86 | 0.95 |
| dupes | 0.33 | 0.80 | 0.00 | 0.62 |
| extract | 0.89 | 0.97 | 0.89 | 0.89 |

With thinking on and asked for a security review, the abliterated 14B broke down: its thinking ended on an unrelated question in Chinese and it answered in Chinese.

### Temperature and context size

At Qwen3's default temperature, extraction scored 0.87 (three runs); at 0.2 it scored 0.98. The log task was the same either way.

homerig gave the 14B a 16k context. After room for thinking and the answer, that left about 9k tokens for files, so bigger inputs were cut. At 32k the 14B uses 13.4 GB, which fits a 16 GB card when no game is running, and leaves about 21k tokens for files. The 23k-token bug report file is still slightly too big at 32k, and `local_task` says so when it cuts it.

### One more thing in the items task

Asked to list items by id, the 14B listed the line numbers homerig puts in front of each line of a file instead. Its answers were right and the scorer counted them as wrong. The task now says which column it means.

## Other models

gpt-oss:20b fits in 16 GB, always thinks, and generates at 142 tokens a second against 57 to 65 for the 14Bs. Three runs each, at its medium effort:

| task | gpt-oss:20b | Qwen3 14B, thinking |
|---|---|---|
| bugs | 1.00 | 0.78 |
| dupes | 0.49 (0, 0.67, 0.80) | 0.87 |
| extract | 1.00 | 0.92 |
| triage | 0.97 | 0.94 |
| codegen | 0.96 | 0.92 |

Overall the two are level (0.88 and 0.89). gpt-oss is faster and better at bugs and extraction; Qwen3 is steadier at finding duplicates.

gemma3:12b, which has no thinking mode, was well behind on one run of each task: triage 0.38, log 0.33, the design doc 0.60, extract 0.73, codegen 0.75.

qwen3:30b-a3b, which is bigger than the card and runs partly from system RAM, was stopped part-way because the machine ran low on memory, so there are no results for it.

## What the local model can't do

Security review. The pentest task is homerig's own gateway as it was before four real holes were found and fixed: web pages could reach the trusted loopback listener, wrong JSON types crashed handlers, a client could raise the context size, and `/pause` took any number. Graded by hand, every local model and setting found none of the four, and most listed problems that don't exist (one claimed command injection in a subprocess call that takes an argument list). Claude Sonnet found all four, plus several more that were real and have since been fixed.

Scanning a large list for a few needles. On the item list Claude scored 0.92. The best local result was 0.58, with thinking on and the list split into 9 chunks; on the whole list the 14B scored 0.25 to 0.33.

Comparing many documents against each other is weaker too: duplicates at 0.87 against Claude's 1.00, and gpt-oss swung between 0 and 0.80.

## Finding similar things is a job for embeddings

On the duplicates task, an embedding model did better than a 14B chat model without thinking, in a few seconds. Each report was embedded and a pair counted as found when each was the other's nearest neighbour:

| method | F1 |
|---|---|
| Qwen3 14B, thinking off | 0.14 |
| nomic-embed-text, report text only | 0.46 |
| qwen3-embedding:0.6b, whole report | 0.77 |
| Qwen3 14B, thinking on | 0.87 |
| Claude | 1.00 |

## What changed in homerig

`local_task` now asks the model to think, with its own token budget, and retries once without thinking if the thinking runs out of room before an answer. It runs at temperature 0.2. The gateway honours OpenAI's `reasoning_effort` for any client; for chat it stays off unless asked for, because it makes answers several times slower. `homerig setup` gives the 14B a 32k context on 16 GB cards. `gateway.models` lets the gateway use standard models for work while the chat keeps abliterated ones. Embedding requests now use the routed model and homerig's keep_alive.

Through the real `local_task` path, with the standard 14B, thinking and temperature 0.2, two runs each: extract 0.95, log 0.89, triage 0.86 and dupes 0.50, the last two on a file cut to fit.

## Delegating again, after the fixes

With the better local answers, Claude behaved differently when told to use homerig first. Two runs each, Claude Sonnet:

| | Claude alone | told to use homerig |
|---|---|---|
| triage score | 0.98, 0.95 | 0.86, 0.86 |
| triage, all input tokens | 36,852 | 29,469 |
| triage, uncached input tokens | about 22,500 | 4,000 to 5,200 |
| triage, time | 10 s | 43 s |
| extract score | 1.00, 1.00 | 1.00, 1.00 |
| extract, all input tokens | 19,786 | 17,078 |

On the 42,000-character bug report file, Claude took the local labels and only spot-checked a few reports, so it read about 80% less new input and 20% less in total. That cost 10 points of accuracy and four times the wait. On the 8,000-character email file it read the file itself either way, and there was no real difference. Before the fixes, the same instruction used more tokens than Claude alone (39,204 on triage), because Claude read the files again. One log run after the fixes scored 1.00, against 0.78 before.

So delegating can save Claude tokens now, on big files, if you accept a less accurate answer and a slower one. Claude still never chose to delegate on its own.

## So what's the point?

For Claude Code, it's a trade you can choose: on big files, telling Claude to use homerig cut its new input by about 80% for an answer that was 10 points less accurate and four times slower. Left to decide, Claude reads the files itself.

The bigger part is a capable model on hardware you already own. Set up properly, a 14B on a 16 GB card comes close to Claude on bounded jobs: reading a log, labelling reports, pulling fields out of emails, explaining test failures, answering from a document, writing small functions. It runs without a subscription, without limits and without sending anything anywhere, which suits batch jobs and private data. It falls well short on open-ended review and on scanning big inputs for a few needles, and those jobs should stay with Claude.

## Running it yourself

```
python bench/models.py --models qwen3:14b --think off on --repeat 3 --items path/to/items.json
python bench/jobs.py embed --models qwen3-embedding:0.6b
python bench/chunked.py --models qwen3:14b --think on --items path/to/items.json
python bench/local_only.py --tasks extract log triage dupes --repeat 2
python bench/compare.py --strategies A B C --tasks triage dupes log
```

The items task needs a copy of a game's item list and isn't shipped; every other fixture is generated from a fixed seed. Most results here are one to three runs, and some cells moved by 0.1 to 0.3 between runs, so treat single numbers as rough.
