---
name: longds-bench
description: "Use for LongDS-Bench data-analysis turns delivered by the runner. Analyze the current question with pysession.py and reuse Python variables across turns in the task's persistent IPython kernel."
license: MIT
---

# LongDS-Bench analysis

Answer the current user question from the provided context and task data. Use Python for calculations, check the results before answering, and report the exact values requested. Use text summaries. Leave the task kernel running for later turns. The runner delivers the questions, scores the answers, and cleans up the kernel.

## Use one IPython kernel per task

Use the script path and data directory supplied by the runner for `PYSESSION` and `DATA_DIR`. Start the kernel once in the background from the persistent Bash session.

```bash
mkdir -p /tmp/longds
python "$PYSESSION" start --conn /tmp/longds/kernel.json \
  --pidfile /tmp/longds/kernel.pid --cwd "$DATA_DIR" \
  > /tmp/longds/kernel.log 2>&1 &
```

Submit each Python block with `pysession.py exec` and the same `--conn`. The connection file points to the live kernel. Imports, functions, and DataFrames remain in its memory across Bash calls and user turns. Running a script with `python step.py` starts a separate interpreter.

## Reuse a DataFrame across turns

On an earlier turn, load the source once and give a reusable intermediate table a meaningful name. Replace the illustrative file and columns with those in the current task.

```bash
python "$PYSESSION" exec --conn /tmp/longds/kernel.json <<'PY'
import pandas as pd

sales = pd.read_csv("sales.csv")
regional_totals = sales.groupby("region", as_index=False)["amount"].sum()
print(regional_totals.nlargest(5, "amount"))
PY
```

On a later turn, reference the existing DataFrame by name. When testing a changed assumption, copy the established baseline before editing it.

```bash
python "$PYSESSION" exec --conn /tmp/longds/kernel.json <<'PY'
scenario = regional_totals.copy()
scenario.loc[scenario["region"] == "West", "amount"] *= 1.10
print(scenario.nlargest(5, "amount"))
PY
```

Reuse live variables directly when available. If you inherit a similarly named table, check that its filters and calculation match the current question before using it.

If a block raises an error, check the state it may already have changed. A client timeout ends the wait while the kernel may still be computing. If the kernel died, report the loss of in-memory state and rebuild the inputs needed for the current turn from the available data.
