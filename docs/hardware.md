# Hardware

homerelay runs anywhere Ollama runs: Windows, macOS and Linux. What depends on your hardware is how fast the local model is, how big a model fits, and whether homerelay can read your GPU's memory and load. It needs those readings to switch models when a game is running.

## Specs

| | Minimum | Recommended |
|---|---|---|
| GPU | 8 GB of video memory (RTX 3060 / 4060 class), or none | 12 to 16 GB (RTX 3060 12 GB, 4070 Ti Super, 4080) |
| RAM | 16 GB | 32 GB, or 64 GB for the larger thinker models |
| Disk | 10 GB free, preferably on an SSD | 50 GB free on an SSD |
| Apple Silicon | 16 GB unified memory | 32 GB or more |

Without a GPU, homerelay still works using the smallest models on the CPU, but expect a few tokens per second.

Keep the models on an SSD. Ollama reads the whole model from disk each time it loads one, and it unloads models a few minutes after the last use.

## What to expect

These numbers come from one machine: RTX 4080 Super (16 GB), Ryzen 7 9800X3D, 32 GB DDR5, Windows 11. Treat them as a rough guide, not a promise.

| Model | Fits on the GPU | Generation speed | Notes |
|---|---|---|---|
| 14B (qwen3, Q4) | Yes | about 73 tokens/s | The default main model on 16 GB cards. |
| 8B (qwen3, Q4) | Yes | about 39 tokens/s | Measured with World of Warcraft running at the same time, which kept the GPU near 97% busy. |
| 35B MoE (Q4, about 32 GB) | No, split with system RAM | 8 to 11 tokens/s | Usable for occasional hard questions. Uses most of 32 GB of RAM. |

Loading the 32 GB model took about 2.5 minutes from a hard drive, compared with roughly 15 seconds expected from an NVMe SSD. Small models load in a few seconds.

For reference, 70 tokens/s is faster than you can read, 10 is about reading speed, and under 3 feels stuck. homerelay moves a turn elsewhere below 3 (`watchdog.min_tps`).

Local models are good at summaries, drafts, explanations and routine questions. They are a long way behind Claude Opus or GPT-class models on hard reasoning and large codebases, which is why homerelay can call those for the parts that need them.

## Support status

"Tested" means someone has run homerelay on that hardware and reported back. It's the honest version of a compatibility list: everything else is unknown, not broken.

| Hardware | Model runs (Ollama) | GPU readings in homerelay | Status |
|---|---|---|---|
| NVIDIA on Windows | Yes | `nvidia-smi` backend | Tested (RTX 4080 Super, Windows 11) |
| NVIDIA on Linux | Yes | `nvidia-smi` backend | Should work, not yet reported |
| AMD on Linux (ROCm) | Yes, on [cards Ollama supports](https://docs.ollama.com/gpu) | `rocm-smi` backend | Written but untested. Testers wanted |
| AMD on Windows | Yes, on cards Ollama supports | None yet | GPU readings help wanted |
| Intel Arc | Through Ollama's Vulkan support | None yet | Help wanted |
| Apple Silicon | Yes (Metal, unified memory) | None yet | Help wanted. The busy-GPU switching matters less on a Mac, but memory readings would let `setup` pick bigger models |
| No GPU | Yes, on the CPU | Not needed | Works, slowly |

Without GPU readings, homerelay skips the busy-GPU checks and always uses the main model. Everything else works the same.

## Testing on your hardware

If your setup isn't marked tested, a report helps a lot, whether it works or not:

1. Install homerelay, then run `homerelay doctor --json` and save the output.
2. Run `homerelay ask --review off "Reply with exactly: pong"`.
3. If you game on the same machine, start a game and try a turn in the chat. Note whether it switched to the light model.
4. Open a [hardware report](https://github.com/deanyo/homerelay/issues/new?template=hardware.yml) with the results.

## Adding a GPU backend

Backends live in [`src/homerelay/gpu.py`](../src/homerelay/gpu.py). Each one is a function that runs a vendor tool and returns name, total/used/free memory in MiB, load in percent, and temperature and power if the tool reports them. Add it to `BACKENDS` with `tested=False` until someone confirms it on real hardware, and add a test with the tool's real output in `tests/test_gpu.py`. A coding agent can do most of this if you give it the tool's output from your machine.
