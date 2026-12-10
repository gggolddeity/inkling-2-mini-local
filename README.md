# Inkling 2 Mini on a small GPU

Scripts, measurements and a small weight patch for running
[Thinking Machines' Inkling 2 Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini) (26B parameters,
3.4B active, looped MoE) locally with [llama.cpp](https://github.com/ggml-org/llama.cpp) on a 6 GB card, plus an
agentic benchmark that drives the model through [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness).

Everything here was measured on one machine: **RTX 2060 6 GB, Ryzen 5 8500G, 32 GB RAM, Windows 11**,
llama.cpp `b12835`, the `ggml-org/Inkling-2-Mini-GGUF` NVFP4 file. Other cards are supported by the launcher's
memory model but were not tested.

## Quick start

```
python install.py            # llama.cpp (Windows + NVIDIA) + 17.6 GB GGUF, SHA-256 verified, builds the patched copy
python serve.py              # chat UI and OpenAI-compatible API on http://127.0.0.1:8090
```

On Linux/macOS build llama.cpp (`b12611` or newer) yourself and run `python serve.py --llama-server /path/to/llama-server`.

| Mode | Command | Context | KV cache | Use |
|---|---|---|---|---|
| chat | `python serve.py` | 16k | f16 | interactive chat |
| agent | `python serve.py --mode agent` | 64k | 4-bit (`q4_0`) | agent harnesses (their prompt alone is ~7k tokens) |
| long | `python serve.py --mode long` | 131k | 8-bit (`q8_0`) | long documents |

`serve.py` reads the free VRAM, puts attention, embeddings and the KV cache on the GPU and then as many expert
layers as fit, looped layers first (they run three times per token). `--dry-run` prints the layout and the command.
`--lan` additionally binds the LAN address and requires the key from `api_key.txt` (see [Remote access](#remote-access)).

## What you need to know before running this model on a small card

**1. `--no-op-offload` is mandatory for partial GPU layouts.** Without it llama.cpp schedules the MoE of the 12
looped layers on the GPU even when their expert weights are assigned to the CPU, and copies ~500 MiB per layer into
the GPU compute buffer: 6.7 GiB on top of everything else. On a 6 GB card the driver silently spills into shared
system memory and free RAM drops to ~1 GB. `llama-fit-params -fitp on -lv 4` shows the breakdown without loading
the model.

**2. Speed** (prompt processing / generation, tokens per second):

| Layout | Prompt | Generation | VRAM |
|---|---|---|---|
| CPU only | 21 | 7.1 | - |
| attention on GPU, all experts on CPU | 26 | 10.0 | 2.8 GB |
| + experts of looped layers 6-9 on GPU (default on 6 GB) | 39 | 12.9 | 5.0 GB |

Perplexity on wikitext-2 is the same for the hybrid layout and CPU-only (7.66 vs 7.67), so partial offload is
numerically sound in this build.

**3. Context.** The KV cache costs 31 KiB per token in f16 (8 global-attention layer passes), half of that in
`q8_0` and a quarter in `q4_0`. `q4_0` is the smallest type llama.cpp's CUDA flash-attention supports; there is no
2-bit KV type, and it would not buy much here because the compute buffer also grows with the context.

| KV type | Max context on 6 GB | Retrieval test (5 records per size) |
|---|---|---|
| f16 | ~80k | - |
| q8_0 | 131k | 24/25 at 4k-120k |
| q4_0 | ~200k (estimated) | 20/20 at 4k-60k |

Reading is the real limit: ~30-40 tokens/s means 18 minutes for 32k tokens and about an hour for 120k.
The advertised 1M-token window would need 26-37 GB of VRAM.

## Reasoning loops and the `endfix` patch

The model card documents "repetitive reasoning". On this setup there were no verbatim loops; there are two different
failure modes, visible when you log the probability of `<|end_message|>` at every reasoning step:

1. **Dithering at the exit.** The model has decided ("Need final only.") but keeps appending "Ensure...", "Good.",
   "Could..." although ending the thought had a 16-59 % probability at each of those points.
2. **Runaway deliberation.** It keeps exploring interpretations and never comes near an exit (probability ~0).

For (1) this repo ships a rank-1 edit of a single row of `output.weight` - the row of `<|end_message|>`:
`w' = w + d`, where `d` (`patches/end_dir.json`) was ridge-fitted on final hidden states so that the logit rises at
missed exits inside reasoning and stays put inside answers. It works because the row is otherwise silent: the raw
logit of `<|end_message|>` is ~49 at exit points and ~1 everywhere else.

Measured effect (single runs, temperature 1.0 - treat small differences as noise):

| | Upstream | Patched |
|---|---|---|
| P(end) at known exit points | 0.20 / 0.16 / 0.32 / 0.59 | 0.62 / 0.69 / 0.68 / 0.80 |
| 57-task suite, effort `none` | 55/57 | 56/57 |
| Median reasoning length on that suite | 625 chars | 544 chars |
| 8 loop-prone prompts, effort `high`, finished within 2500 tokens | 5/8 | 5/8 |

So the patch shortens reasoning a little and does no harm, but it does **not** fix (2). What does is a hard cap on
thinking tokens: `--reasoning-budget 1024` (per request: `reasoning_budget_tokens`). With it 7 of the 8 loop-prone
prompts finish, and the full recommended configuration (patched weights, effort `low`, budget 1024, `min-p 0.05`)
scores 57/57. `serve.py` uses these defaults; `--original` selects the untouched weights.

`install.py` builds the patched file from the verified upstream GGUF; `bench/gguf_patch.py ... restore --undo` puts
the original bytes back.

## Benchmarks

All scripts are standard-library Python (numpy only for `hidden_states.py`) and talk to a running server.

| Script | What it measures |
|---|---|
| `bench/bench_speed.py` | prompt / generation speed and memory for several offload layouts |
| `bench/bench_tasks.py` | 57 auto-graded tasks: maths, logic, code (executed), JSON, Russian, instructions, knowledge, tool calls, summaries |
| `bench/bench_context.py` | key-value retrieval from a registry of growing size (recall, speed, memory) |
| `bench/bench_loops.py` | loop-prone prompts with early abort on detected repetition |
| `bench/probe_end.py`, `bench/hidden_states.py` | exit-probability traces and the fit of the patch direction |

## Agent benchmark (`agentbench/`)

24 multi-step tasks in two tiers plus one context-compaction probe. Each task is a fresh workspace, an instruction
and a hidden check; every check is proven by a reference solution (`--selftest`: it must fail on the untouched
workspace and pass on the solution).

- **basic (18):** fix failing tests, implement from a spec, rename across files, log / CSV / SQLite analysis,
  JSON config edit, careful file clean-up, git workflow, a bash script, a Russian-language CSV edit, ...
- **hard (6):** make quadratic code handle 200k elements, an expression parser without `eval`, a key-value store
  with nested transactions, reconciliation of two messy exports, incident tracing across four service logs,
  refactoring under a byte-identical-output lock.

```
python agentbench/run.py --selftest                         # verify every check with its reference solution
python agentbench/run.py --base-url http://host.docker.internal:8090/v1 --ctx 65536
python agentbench/run.py --tier hard                        # or: --tasks id1,id2
python agentbench/run.py --tasks compaction_probe           # auto-compaction test
```

Safety: the harness, every command the model issues and the checks run inside a Docker container that only
sees the task workspace; checks run with networking disabled. Do not run an agent with shell access directly on
your machine - the model card itself warns about destructive actions.

The harness is DeepSeek Harness in headless mode (`dsh headless --json`), pinned to `0.2.2-rc.5` in the image.
`agentbench/dsh/inkling.patch.yml` declares the local server as a provider (endpoint, key and window come from
environment variables) and configures the harness' built-in **auto-compaction**. To add another harness, add an
adapter function to `HARNESSES` in `run.py` that returns the mounts, environment and command line.

### Things that matter for a local model

- The harness' system prompt and tool definitions are ~6,900 tokens. A 16k window leaves almost nothing; use
  `serve.py --mode agent` (64k with the 4-bit KV cache). The prefix is cached between tasks, so only the first
  call pays for it.
- dsh starts compaction at `floor(min(W * thresholdRatio, W - O - headroomTokens))` and the default headroom is
  65,536 tokens, sized for 1M-token models. With a local window that trigger is negative and compaction silently
  never runs - the turn just ends with `max-tokens`. The overlay sets `headroomTokens`, the summary cap and a
  lower threshold explicitly.
- Compaction is not free here: every pass is an extra model call plus re-reading the shortened context.

## Agent results

Reference machine, `serve.py --mode agent --lan` (patched weights, 64k, `q4_0` KV, effort `low`, reasoning budget
1024), DeepSeek Harness 0.2.2-rc.5, one run per task:

| Tier | Passed | Wall time | Model calls per task | Timeouts |
|---|---|---|---|---|
| basic | 18/18 | 29.5 min | 4.7 | 0 |
| hard | 6/6 | 26.7 min | 5.5 | 0 |

Compaction probe (window declared as 16k so that reading 12 files overflows it): **passed**, the context was
compacted 4 times and both the passphrase from the first file and the running total survived. It took 18.5
minutes, against 1-4 minutes for tasks of similar size without compaction.

The pool does not find this model's ceiling: all 24 tasks are self-contained and need at most one new file of
code. Treat the score as "typical small agent chores work reliably", not as a ranking against larger benchmarks.

## Remote access

Tested on a MikroTik with RouterOS 6, which has no WireGuard: `docs/mikrotik_openvpn_v6.rsc` sets up an OpenVPN
server whose clients can open connections to `PC:8090` and nothing else, plus a split-tunnel client profile
(`route-nopull` + one host route), so everything else on the client keeps its usual path or its own VPN.
Two things found on the way:

- A dst-nat rule that matches a port without a destination address (here "any TCP to 8080 goes to another host")
  silently captures traffic from the tunnel too. The template adds an `accept` in `dstnat` before it.
- If the PC itself runs a full-tunnel VPN, its replies to tunnel clients leave through that VPN. The template
  masquerades tunnel traffic towards the PC, so the PC answers the router.

The RouterOS 7 alternative:

`python serve.py --lan` (or `start_server.ps1 -Lan`) binds the LAN address and requires an API key.
`setup_firewall.ps1` (run elevated) allows inbound connections only from the router and the WireGuard subnet, and
`docs/mikrotik_wireguard.rsc` is a RouterOS 7 template that lets one WireGuard peer reach only `PC:8090`.
Do not publish the port directly: llama-server is not hardened for the open internet.

## Limitations

- One machine, single runs at temperature 1.0: differences of one or two tasks are noise.
- The launcher's memory model is calibrated on the NVFP4 GGUF and a 6 GB card; on other cards check with `--dry-run`.
- `min-p 0.05` follows a community report about inflected languages and was not isolated here.
- llama.cpp support for looped models is days old; flags and behaviour may change. Re-run the benchmarks after updating.
