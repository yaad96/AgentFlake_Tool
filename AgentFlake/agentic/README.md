# Agentic Flaky-Test Repair

This directory contains the active AgentFlake runner. Paths below are written
from the repository root, starting with `AgentFlake/`.

## Run One Case

```bash
cd AgentFlake/agentic
python3 run_agentic.py oktahookssdkjavahooks9187787createUserTest --models claude --runs 1
```

Use a different case ID with the same command shape:

```bash
cd AgentFlake/agentic
python3 run_agentic.py <case-id> --models claude --runs 1
```

## Run Bulk Cases

```bash
cd AgentFlake/agentic
python3 run_agentic_bulk.py --models claude --runs 1
```

Preview a bulk run without executing cases:

```bash
cd AgentFlake/agentic
python3 run_agentic_bulk.py --models claude --runs 1 --dry-run
```

## Run the 164 Evaluation Subjects

From the repository root, preview exactly the 164 subjects in
`AgentFlake/all_results.csv` (41 each of ID, NIO, OD, and TD):

```bash
python3 AgentFlake/agentic/run_agentic_bulk.py \
  --subjects-csv AgentFlake/all_results.csv --expected-count 164 \
  --models claude-sonnet-4-6 --runs 1 --dry-run
```

Remove `--dry-run` to execute. A dry run validates the input configuration and
prints commands; it does not download subject archives, call an LLM, build
projects, or prove that all tests can complete. The historical result CSV is
used only to select subject IDs, not to supply expected outcomes to the repair
agent. Its trailing summary/blank rows are ignored. Execution details come from
`AgentFlake/test_config.csv`; absent subjects and category mismatches are errors.

### Google Sheets

Import `all_results.csv` into a Google Sheet, allow it to be read without a
Google login, and substitute its URL for `--subjects-csv`:

```bash
python3 AgentFlake/agentic/run_agentic_bulk.py \
  --subjects-csv 'https://docs.google.com/spreadsheets/d/SHEET_ID/edit#gid=0' \
  --expected-count 164 --models claude-sonnet-4-6 --runs 1 --dry-run
```

The URL's `gid` selects the tab. For a private sheet, download that tab as CSV
and pass its local filename instead. A sheet with complete execution settings
can also be passed as `--csv`; it must contain the same 11 column headers as
`test_config.csv`. Cells containing commas, double quotes, or newlines are
rejected because the type-specific shell runners cannot represent them.

Selected configuration rows are validated and saved under
`AgentFlake/data/input_snapshots/`. An absolute `AGENTFLAKE_CSV` environment
variable passes that snapshot through the dispatcher, repeated-run harness,
type-specific shell runner, context tools, and verifier. Changes to the sheet
during execution therefore do not alter the configuration of a running batch.

`--types`, `--start-from`, and `--limit` can restrict/resume a batch. Adjust or
omit `--expected-count` when intentionally selecting fewer than 164 cases.
Five post-fix confirmations are configured by `VERIFY_PASS_RUNS` in
`agentic_config.py`; these begin only after initial verification passes.

## Prerequisites

Install dependencies:

```bash
cd AgentFlake
python3 -m pip install -r requirements.txt
```

Set the key for the provider you run:

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
export OPENAI_API_KEY="sk-..."
```

Docker must be running. If a required image is missing, the per-type script
builds it from one of the Dockerfiles in `AgentFlake/`.

## Supported Types

| CSV `test_type` | Script invoked |
|---|---|
| `od` | `AgentFlake/agentic/run_agentic_od.sh` |
| `td` | `AgentFlake/agentic/run_agentic_td.sh` |
| `id` | `AgentFlake/agentic/run_agentic_id.sh` |
| `nio` | `AgentFlake/agentic/run_agentic_nio.sh` |
| `unclassified` / `unassigned` | `AgentFlake/agentic/run_agentic_unclassified.sh` |
| `brittle` / `britle` | `AgentFlake/agentic/run_agentic_brittle.sh` |

## Important Files

| Path | Purpose |
|---|---|
| `AgentFlake/agentic/run_agentic.py` | Main command for one case; reads the CSV and starts the repeated-run harness. |
| `AgentFlake/agentic/run_agentic_bulk.py` | Runs many CSV rows in order. |
| `AgentFlake/agentic/run_agentic_pass_at_k.py` | Runs one case multiple times and archives each attempt. |
| `AgentFlake/agentic/agentic_orchestrator.py` | Chooses the Anthropic or OpenAI backend for the repair loop. |
| `AgentFlake/agentic/agent_tools.py` | Tools the LLM uses to inspect tests, source files, logs, and examples. |
| `AgentFlake/agentic/agentic_verify.py` | Re-runs validation after a patch is applied. |
| `AgentFlake/LLM Scripts/apply_fix.py` | Applies the patch and writes patch/compile results. |
| `AgentFlake/LLM Scripts/assemble_llm_context.py` | Shared source-code and log-extraction helpers. |

## Outputs

Run artifacts are written under:

```text
AgentFlake/data/<container>/Steps_Output_Files/
```

Run archives are written under:

```text
AgentFlake/data/AGENTIC_FULL_RUNS/<container>_runs/
```
