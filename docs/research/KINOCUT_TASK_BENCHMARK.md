# Task-level Kinocut MCP benchmark

The benchmark checks whether a model can finish 20 everyday video and audio edits on each MCP surface. Every trial starts a fresh model conversation over a ten-second synthetic clip. FFprobe and content checks judge the saved file.

## Results

Across the 60 attempts per version, the 2.0.1 build finished 54 edits versus 44 on 1.16.5. Average tokens fell 50% and average tool calls fell 32%. Failed calls fell from 32 to 16. First calls passed less often on the 2.0.1 build, and all three models missed the audio removal and frame-rate edits there.

| Server | Model | Edits passed | Tokens per edit | Tool calls per edit | Retries | First call passed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1.16.5 | `k3` | 15/20 | 62,510 | 5.65 | 15 | 19/20 |
| 1.16.5 | `k3.1-pro` | 14/20 | 72,672 | 7.60 | 10 | 20/20 |
| 1.16.5 | `kimi-for-coding` | 15/20 | 52,702 | 5.05 | 7 | 20/20 |
| 2.0.1-b8ed099b | `k3` | 18/20 | 26,970 | 3.25 | 8 | 18/20 |
| 2.0.1-b8ed099b | `k3.1-pro` | 18/20 | 39,816 | 5.60 | 2 | 20/20 |
| 2.0.1-b8ed099b | `kimi-for-coding` | 18/20 | 27,238 | 3.60 | 6 | 17/20 |

## Method

- The baseline runs the published Kinocut 1.16.5 package with its default MCP surface. The candidate is an installed Kinocut 2.0.1 build from Forgejo commit `b8ed099b0cfee46582677a7ef94a63ace2bbae1b`. Its 536 installed package files match that Git revision. The servers advertise 20 and 18 tools respectively.
- The three models use the same Kimi Code Chat Completions endpoint and the same limit of 4,096 output tokens per request. The requested model IDs are `kimi-for-coding`, `k3`, and `k3.1-pro`. The runner allows up to 12 model turns per edit.
- Tokens include all reported input and output tokens across the task. Retries count failed tool calls, including calls whose arguments cannot be parsed. A first discovery call can pass. A trial with zero calls contributes no first-call success. A successful first call can still leave the edit unfinished.
- The runner scores output with task-specific checks such as dimensions, codec, duration, and sampled media. These checks cover the synthetic fixture and the rules in the script.
- The run used Python 3.14.6 and FFmpeg 8.1 on macOS. Each cell reports one completed trial per edit. Model service updates and sampling can change subsequent results.
- Five interrupted trials were replayed. Two hit an outbound privacy guard, two hit an argument parsing error in the runner, and one timed out. Their partial counts are excluded. The runner now counts malformed arguments and usage and gives the model a correction.

## Reproduce

Use a separate checkout at the candidate commit and install its dependencies with the repository lockfile. From this checkout, set `KIMI_API_KEY` to a key for your existing [Kimi Code subscription](https://www.kimi.com/code/docs/en/kimi-code/models.html). Record the resulting JSON from this command. Set `candidate_checkout` to the absolute path of the separate checkout.

```bash
OPENAI_BASE_URL=https://api.kimi.com/coding/v1 OPENAI_API_KEY="$KIMI_API_KEY" \
  python scripts/task_benchmark.py \
  --server "1.16.5=$baseline_bin --mcp" \
  --server "2.0.1-b8ed099b=$candidate_checkout/.venv/bin/kinocut --mcp" \
  --model openai:kimi-for-coding --model openai:k3 --model openai:k3.1-pro \
  --openai-max-tokens 4096 --out bench.json
```

Set `baseline_bin` to the `kinocut` executable in a separate environment with the 1.16.5 package installed. Use the same FFmpeg installation for both servers.

For the first-call acceptance check, select the repaired revision as the single server and add `--first-call-only`.
Each trial executes just the first tool invocation and stops before any retry or follow-up. Compare the
First call column with the requirement of at least 19 of 20 for each model. Use a complete run to measure edit success.
