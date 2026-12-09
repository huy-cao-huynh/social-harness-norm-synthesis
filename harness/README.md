# tau2-harness

Runs [tau2-bench](https://github.com/sierra-research/tau2-bench) tasks with
every message between the agent and the user simulator sent through a Social
Harness daemon, which enforces an experiment's norms. It is step 3 of the
pipeline in the [repository README](../README.md): re-running tasks with a
candidate norm set loaded.

## How it works

- **Pass-through.** Each side's LLM is given the norms in its system prompt and
  writes every act itself. The adapter sends that text unchanged with the
  side's own token, and delivers it to the other side only if the daemon
  stored it. A refused message is not delivered: the daemon's feedback goes
  back to the same LLM, which writes it again. After 3 refusals in a row the
  simulation ends as tau2's `user_error` or `agent_error`, scores 0, and is
  marked as a harness failure.
- **Text rules.** A norm field with a `:description` is a text rule, which the
  daemon's decision provider, TypeSafe's Jev, judges. With
  `SHARNESS_DECISION_PROVIDER_KEY` set, the runner configures every daemon with
  the Jev model `--decision-provider-model` (default `jev-1.14.0`, a pinned
  version, since the `jev-latest` alias moves). Without the key, a norm set
  with text rules can't run: the daemons refuse to start, and the runner stops
  before any simulation. A check Jev can't complete (`unavailable`) is retried
  with the same text after 2, 4 and 8 seconds, and counts as no refusal. If all
  four attempts are unavailable, the simulation ends with an `error`, blamed on
  neither side; re-run it.
- **Outside the harness.** Tool calls stay inside tau2. tau2's fixed opening
  greeting ("Hi! How can I help you today?") comes from its orchestrator, not
  the agent, so the user's first message starts the norm's instance.
- **Ending.** tau2 ends a simulation when the user's text contains
  `###STOP###`, `###TRANSFER###` or `###OUT-OF-SCOPE###`. A norm for tau2
  therefore has the client end with an act that carries that token in a field,
  such as `(end :norm tau-conversation :signal "###STOP###")`.
- **Workers.** Each worker runs its own `sharnessd` on its own port and
  database, and runs its simulations one after another. Each simulation is its
  own conversation, under its own client identity. A daemon restarts with
  fresh tokens every `--tasks-per-daemon` simulations, or before its local
  tokens' one-hour limit, and keeps its database.

## Setup

The folders `social-harness/`, `tau2-bench/` and
`social-harness-norm-synthesis/` sit side by side.

1. Build the daemon: `pnpm build` in `social-harness/`.
2. Have PostgreSQL running locally; `createdb` and `psql` must work without a
   password. `PGUSER`, `PGHOST` and `PGPORT` override the defaults.
3. Install: `uv sync` in this folder. It installs `tau2-bench` from the folder
   beside this repository, unmodified.
4. Put model keys in `tau2-bench/.env` (git-ignored there), which tau2 loads
   when it is imported, or in the environment, which takes precedence. Use the
   names LiteLLM expects, such as `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`; for an
   OpenAI-compatible server, also `OPENAI_API_BASE` and an `openai/<model>`
   model string. Never pass a key in `--*-llm-args`: the runner writes those to
   `run.json`.
5. For norms with text rules, put the Jev key in the same file as
   `SHARNESS_DECISION_PROVIDER_KEY`. `run.json` records the provider settings,
   never the key.

## Grading

tau2 grades with the database check plus, for some tasks, an LLM judge: the
communicate-info judge (airline) and the NL-assertion judge (retail). By
default these are tau2's pinned judge models. `--judge-llm <model>` (with `--judge-llm-args`)
sets both; `--communicate-scorer substring` grades communicate-info without a
model. `run.json` records the judges used. Use the same judges in every
condition you compare.

Each simulation is saved before it is graded. A grading failure is recorded as
`grading_error` with no reward, and the transcript and traces are kept.

## Tasks

Tasks load as `tau2 run` binds them for English text runs: tau2's English pack
replaces some registry tasks with reviewed versions under the same ids.
`run.json` lists the replaced ids. `--registry-tasks` uses the
unreviewed registry tasks instead.

## Experiments

An experiment is a folder in `../experiments/`:

```
experiments/<name>/
  norms/    # optional: the .lisp norm documents the daemons load
  runs/     # written by the runner
    <split>/  # the --task-split, or all
      <time>-<domain>-<model>/   # one folder per run
```

With a `norms/` folder the experiment runs under Social Harness; without one it
runs plain tau2, as the baseline. A candidate from norm synthesis becomes an
experiment by copying its folder to `../experiments/<name>/norms/`.

## Running

```sh
cd harness

uv run tau2-harness ../experiments/<name> \
  --domain airline --agent-llm openai/gpt-4.1 --user-llm openai/gpt-4.1 \
  --num-tasks 5 --num-trials 1 --workers 2
```

`uv run tau2-harness --help` lists every option, including `--task-split`,
`--task-ids`, `--judge-llm` and `--keep-databases`. `summary.jsonl` has one row
per simulation: reward, termination, refusals, message and tool-call counts per
side, tokens per side (refused generations included), cost and duration. Each run writes
`../experiments/<name>/runs/<split>/<time>-<domain>-<model>/`; the runner's module
documentation lists its contents. `traces/` in a run folder is the input for
norm synthesis: give `traces/outcomes/` as an exclusion so the analysis leaves
rewards unread.

## Testing without a model

`tests/scripted_run.py` replaces both LLMs with a script that writes acts, one
of them refused, and runs everything else for real: daemons, tau2's
orchestrator, export and traces. `SCRIPT=fail` makes the user write only
prose, to exercise the three-refusal failure.

```sh
uv run python tests/scripted_run.py ../experiments/<name> \
  --domain airline --task-ids 0 1 2 --workers 2 --agent-llm scripted --user-llm scripted
```

The script writes `open`, `reply` or `say`, and `end` acts, so the experiment's
norm must declare those acts, or have no `norms/` folder. Pick tasks whose
evaluation needs no LLM; tasks with communication checks call
the evaluator's model.
