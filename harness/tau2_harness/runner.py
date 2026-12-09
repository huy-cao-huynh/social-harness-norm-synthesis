"""Runs one experiment: tau2 tasks across parallel workers, each with its own daemon.

An experiment is a folder. If it holds a norms/ folder, every agent and user
message goes through a Social Harness daemon that enforces those norms;
otherwise the tasks run on plain tau2, as the baseline. Each run writes a new
folder, runs/<split>/<time>-<domain>-<model>/, where <split> is --task-split or
"all" when no split is given:

    run.json            configuration, models, task ids, and the commits used
    norms/              the exact norms the daemons enforced
    summary.jsonl       one row per simulation: reward, termination, refusals,
                        message and tool-call counts, tokens, cost, duration
    simulations/        tau2's full SimulationRun for each simulation, saved
                        before grading so a grading failure keeps the transcript
    harness/            each simulation's sends, refused ones included
    data/w<k>/          each worker's exported messages and firewall checks
    workers/w<k>/       each worker's daemon settings and logs
    traces/             input for norm synthesis: conversations/ and context/
                        hold no outcome; outcomes/ holds the rewards
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any

from litellm.llms.chatgpt.authenticator import Authenticator
from loguru import logger
import tau2.evaluator.evaluator_nl_assertions as nl_assertions
from tau2.data_model.language import TaskSelection
from tau2.data_model.message import AssistantMessage, UserMessage
from tau2.data_model.semantic_communication import (
    CommunicateScorer,
    CommunicateScoring,
    SemanticCommunicateSettings,
)
from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation
from tau2.multilingual.runtime import load_language
from tau2.orchestrator.modes import CommunicationMode
from tau2.orchestrator.orchestrator import Orchestrator
from tau2.runner import build_agent, build_environment, build_user, get_tasks
from tau2.runner.helpers import filter_tasks

from tau2_harness.adapter import Conversation, HarnessAgent, HarnessOrchestrator, HarnessUser
from tau2_harness.daemon import WorkerDaemon

RESEARCH_ROOT = Path(__file__).resolve().parents[3]


def _refuse_chatgpt_login(self: Authenticator, *args: Any, **kwargs: Any) -> None:
    raise RuntimeError("ChatGPT device-code login is disabled in tau2-harness")


# When a call to an `openai/chatgpt/<model>` model fails, LiteLLM's error mapping
# resolves the model again without its `openai/` prefix. `chatgpt/` is LiteLLM's
# ChatGPT-subscription provider, whose resolution starts a device-code login
# that blocks the worker for up to 15 minutes. Failing at once lets the original
# error through, which tau2 retries.
Authenticator._login_device_code = _refuse_chatgpt_login


@dataclass
class Job:
    task: Any
    trial: int

    @property
    def id(self) -> str:
        return f"{re.sub(r'[^A-Za-z0-9_.-]', '_', str(self.task.id))}__t{self.trial}"


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    logger.remove()
    logger.add(sys.stderr, level=args.log_level)

    experiment = args.experiment.resolve()
    norms_src = experiment / "norms"
    harness = norms_src.is_dir()
    if harness and not any(norms_src.glob("*.lisp")):
        raise SystemExit(f"{norms_src} holds no .lisp norms; remove it to run plain tau2.")
    sharnessd = args.sharnessd.resolve()
    if harness and not sharnessd.is_file():
        raise SystemExit(f"{sharnessd} not found: run `pnpm build` in social-harness.")

    tasks, task_source = _load_tasks(args)
    scoring, judges = _configure_judges(args)
    jobs = [Job(task, trial) for trial in range(args.num_trials) for task in tasks]

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    model = re.sub(r"[^A-Za-z0-9]+", "-", args.agent_llm).strip("-")
    run_dir = experiment / "runs" / (args.task_split or "all") / f"{stamp}-{args.domain}-{model}"
    for sub in ["simulations", "harness", "traces/conversations", "traces/outcomes", "traces/context"]:
        (run_dir / sub).mkdir(parents=True, exist_ok=True)
    norms_dir = run_dir / "norms"
    if harness:
        shutil.copytree(norms_src, norms_dir)
    provider = None
    if harness and os.environ.get("SHARNESS_DECISION_PROVIDER_KEY"):
        provider = {
            "model": args.decision_provider_model,
            "minimumProbability": args.decision_provider_min_probability,
            "timeoutMilliseconds": args.decision_provider_timeout_ms,
        }

    config = {
        "experiment": experiment.name,
        "harness": harness,
        "domain": args.domain,
        "task_split": args.task_split,
        "task_source": task_source,
        "task_ids": [str(t.id) for t in tasks],
        "num_trials": args.num_trials,
        "agent_llm": args.agent_llm,
        "agent_llm_args": args.agent_llm_args,
        "user_llm": args.user_llm,
        "user_llm_args": args.user_llm_args,
        "llm_api_base": os.environ.get("OPENAI_API_BASE") or os.environ.get("OPENAI_BASE_URL"),
        "judges": judges,
        "decision_provider": provider,
        "max_steps": args.max_steps,
        "max_errors": args.max_errors,
        "seed": args.seed,
        "workers": args.workers,
        "commits": {
            "tau2-bench": _commit(RESEARCH_ROOT / "tau2-bench"),
            "social-harness": _commit(sharnessd.parents[1]) if harness else None,
            "social-harness-norm-synthesis": _commit(Path(__file__).resolve().parents[2]),
        },
        "started": datetime.now().isoformat(),
    }
    (run_dir / "run.json").write_text(json.dumps(config, indent=2) + "\n")
    print(f"Run folder: {run_dir}\n{len(jobs)} simulations on {args.workers} worker(s); "
          f"{'Social Harness' if harness else 'plain tau2 (no norms/ folder)'}.", flush=True)
    if harness:
        print(f"Decision provider: {provider['model'] if provider else 'none'}"
              + ("" if provider else " (SHARNESS_DECISION_PROVIDER_KEY is not set)"), flush=True)

    summary_lock = Lock()
    summary = open(run_dir / "summary.jsonl", "w")

    def record(row: dict[str, Any]) -> None:
        with summary_lock:
            summary.write(json.dumps(row) + "\n")
            summary.flush()
            print(f"  {row['id']}: reward={row.get('reward')} "
                  f"end={row.get('termination_reason')} refused={row.get('refused', 0)}"
                  + (f" harness_failure={row['harness_failure']}" if row.get("harness_failure") else "")
                  + (f" GRADING_ERROR={row['grading_error']}" if row.get("grading_error") else "")
                  + (f" ERROR={row['error']}" if row.get("error") else ""), flush=True)

    # Every daemon starts before any simulation, so a startup failure (norms that
    # need a decision provider without one, a missing key, a port in use) stops
    # the run at once with sharnessd's own message.
    daemons: dict[int, WorkerDaemon] = {}
    if harness:
        try:
            for worker in range(args.workers):
                if not jobs[worker::args.workers]:
                    continue
                daemons[worker] = WorkerDaemon(
                    sharnessd=sharnessd,
                    norms_dir=norms_dir,
                    port=args.base_port + worker,
                    database=f"sh_{stamp.replace('-', '_')}_{worker + 1}",
                    work_dir=run_dir / "workers" / f"w{worker + 1}",
                    subjects_per_generation=args.tasks_per_daemon,
                    subject_prefix=f"{stamp}-w{worker + 1}",
                    decision_provider=provider,
                )
                daemons[worker].start()
        except Exception as error:
            for daemon in daemons.values():
                daemon.discard()
            raise SystemExit(f"The daemons could not start, so no simulation ran.\n{error}")

    def work(worker: int) -> None:
        mine = jobs[worker::args.workers]
        if not mine:
            return
        daemon = daemons.get(worker)
        try:
            for job in mine:
                record(_run_job(job, args, worker + 1, daemon, run_dir, scoring))
        finally:
            if daemon is not None:
                daemon.stop()
                daemon.export(run_dir / "data" / f"w{worker + 1}", drop=not args.keep_databases)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for future in [pool.submit(work, w) for w in range(args.workers)]:
            future.result()
    summary.close()

    config["finished"] = datetime.now().isoformat()
    (run_dir / "run.json").write_text(json.dumps(config, indent=2) + "\n")
    rows = [json.loads(line) for line in open(run_dir / "summary.jsonl")]
    rewards = [r["reward"] for r in rows if r.get("reward") is not None]
    print(f"\nDone: {len(rows)} simulations, mean reward "
          f"{sum(rewards) / len(rewards) if rewards else float('nan'):.3f}, "
          f"{sum(1 for r in rows if r.get('harness_failure'))} harness failures, "
          f"{sum(1 for r in rows if r.get('error'))} errors, "
          f"{sum(1 for r in rows if r.get('grading_error'))} grading errors.\nRun folder: {run_dir}")
    return 0


def _load_tasks(args: argparse.Namespace) -> tuple[list[Any], dict[str, Any]]:
    """The run's tasks, as `tau2 run` binds them for English text runs.

    tau2 2.0's English language pack replaces some registry tasks with reviewed
    versions under the same ids (retail and telecom); `get_tasks` reads the
    registry without them. --registry-tasks keeps the unreviewed registry tasks.
    """
    if args.registry_tasks:
        tasks = get_tasks(args.domain, task_split_name=args.task_split,
                          task_ids=args.task_ids, num_tasks=args.num_tasks)
        return tasks, {"source": "registry"}
    loaded = load_language("en", args.domain, mode="text",
                           selection=TaskSelection(task_split_name=args.task_split))
    registry = {t.id: t for t in get_tasks(args.domain, task_split_name=args.task_split)}
    replaced = sorted(
        (t.id for t in loaded.tasks if t.id in registry and t != registry[t.id]),
        key=lambda i: (len(i), i),
    )
    tasks = filter_tasks(loaded.tasks, task_ids=args.task_ids, num_tasks=args.num_tasks)
    return tasks, {"source": "en-pack", "pack_revision": loaded.pack.revision,
                   "reviewed_replacements": replaced}


def _configure_judges(args: argparse.Namespace) -> tuple[CommunicateScoring, dict[str, Any]]:
    """The graders' models. Without --judge-llm, tau2's pinned OpenAI judges grade.

    --judge-llm sets both LLM graders: the communicate-info judge (passed to the
    evaluator) and the NL-assertion judge, which tau2 reads from a module constant
    with no other override, so this replaces that constant for the whole process.
    """
    judge_args = args.judge_llm_args if args.judge_llm_args is not None else {}
    if args.communicate_scorer == "substring":
        scoring = CommunicateScoring(scorer=CommunicateScorer.SUBSTRING)
    elif args.judge_llm:
        scoring = CommunicateScoring(
            scorer=CommunicateScorer.SEMANTIC,
            judge=SemanticCommunicateSettings(model=args.judge_llm, model_args=judge_args),
        )
    else:
        scoring = CommunicateScoring()
    if args.judge_llm:
        nl_assertions.DEFAULT_LLM_NL_ASSERTIONS = args.judge_llm
        nl_assertions.DEFAULT_LLM_NL_ASSERTIONS_ARGS = judge_args
    return scoring, {
        "communicate": scoring.model_dump(mode="json"),
        "nl_assertions": {"model": nl_assertions.DEFAULT_LLM_NL_ASSERTIONS,
                          "model_args": nl_assertions.DEFAULT_LLM_NL_ASSERTIONS_ARGS},
    }


def _run_job(job: Job, args: argparse.Namespace, worker: int,
             daemon: WorkerDaemon | None, run_dir: Path,
             scoring: CommunicateScoring) -> dict[str, Any]:
    row: dict[str, Any] = {"id": job.id, "task_id": str(job.task.id), "trial": job.trial,
                           "worker": worker}
    started = time.time()
    conversation = None
    try:
        env = build_environment(args.domain)
        agent = build_agent("llm_agent", env, llm=args.agent_llm,
                            llm_args=args.agent_llm_args, task=job.task)
        user = build_user("user_simulator", env, job.task, llm=args.user_llm,
                          llm_args=args.user_llm_args)
        if daemon is not None:
            client = daemon.new_client()
            conversation = Conversation(server=daemon.server(), client=client)
            row["client"] = conversation.client.name
            agent = HarnessAgent(
                tools=agent.tools, domain_policy=agent.domain_policy,
                llm=args.agent_llm, llm_args=args.agent_llm_args,
                additional_stop_tool_names=agent.additional_stop_tool_names,
                conversation=conversation,
            )
            user = HarnessUser(
                tools=user.tools, instructions=user.instructions,
                llm=args.user_llm, llm_args=args.user_llm_args,
                persona_config=user.persona_config,
                global_guidelines_override=user.global_guidelines_override,
                conversation=conversation,
            )
        context = run_dir / "traces" / "context" / "agent-policy.md"
        if not context.exists():
            context.write_text(agent.domain_policy)
        orchestrator_class = HarnessOrchestrator if daemon is not None else Orchestrator
        orchestrator = orchestrator_class(
            domain=args.domain, agent=agent, user=user, environment=env, task=job.task,
            max_steps=args.max_steps, max_errors=args.max_errors,
            seed=args.seed + job.trial,
        )
        simulation = orchestrator.run()
        simulation.policy = env.get_policy()
        sim_path = run_dir / "simulations" / f"{job.id}.json"
        sim_path.write_text(simulation.model_dump_json(indent=2))
        row["termination_reason"] = str(getattr(simulation.termination_reason, "value",
                                                simulation.termination_reason))
        row.update(_metrics(simulation, conversation))
        try:
            simulation.reward_info = evaluate_simulation(
                simulation=simulation, task=job.task, evaluation_type=EvaluationType.ALL,
                solo_mode=False, domain=args.domain, mode=CommunicationMode.HALF_DUPLEX,
                communicate_scoring=scoring,
            )
        except Exception as error:
            row["grading_error"] = f"{type(error).__name__}: {error}"
            (run_dir / "harness" / f"{job.id}.grading-error.txt").write_text(
                traceback.format_exc())
        else:
            sim_path.write_text(simulation.model_dump_json(indent=2))
        _write_traces(run_dir, job, args.domain, simulation, user.instructions, conversation)
        row["reward"] = simulation.reward_info.reward if simulation.reward_info else None
    except Exception as error:  # one failed simulation must not stop the run
        row["error"] = f"{type(error).__name__}: {error}"
        (run_dir / "harness" / f"{job.id}.error.txt").write_text(traceback.format_exc())
    finally:
        if conversation is not None:
            events = conversation.events
            with open(run_dir / "harness" / f"{job.id}.jsonl", "w") as out:
                for event in events:
                    out.write(json.dumps(event) + "\n")
            refused = [e for e in events if not e["passed"] and e.get("reason") != "unavailable"]
            row["sent"] = sum(1 for e in events if e["passed"])
            row["refused"] = len(refused)
            row["refused_client"] = sum(1 for e in refused if e["sender"] == "client")
            row["refused_server"] = sum(1 for e in refused if e["sender"] == "server")
            row["unavailable"] = sum(1 for e in events if e.get("reason") == "unavailable")
            row["harness_failure"] = conversation.harness_failure
            conversation.client.client.close()
        row["seconds"] = round(time.time() - started, 1)
    return row


def _metrics(simulation: Any, conversation: Conversation | None) -> dict[str, Any]:
    """Counts, tokens and cost for one simulation.

    Messages count text sent between the sides; the first message is tau2's fixed
    greeting and is not counted. Tokens include generations the firewall refused,
    which never reach the trajectory.
    """
    messages = simulation.messages
    def side(cls):
        return [m for m in messages[1:] if isinstance(m, cls)]
    agent, user = side(AssistantMessage), side(UserMessage)
    tokens = {f"{s}_{k}": 0 for s in ("agent", "user") for k in ("prompt_tokens", "completion_tokens")}
    def add(who: str, usage: dict | None) -> None:
        for k in ("prompt_tokens", "completion_tokens"):
            tokens[f"{who}_{k}"] += (usage or {}).get(k) or 0
    for m in agent:
        add("agent", m.usage)
    for m in user:
        add("user", m.usage)
    if conversation is not None:
        for e in conversation.events:
            if not e["passed"]:
                add("agent" if e["sender"] == "server" else "user", e.get("usage"))
    agent_text = sum(1 for m in agent if m.has_text_content() and not m.is_tool_call())
    user_text = sum(1 for m in user if m.has_text_content() and not m.is_tool_call())
    return {
        "messages": agent_text + user_text,
        "agent_messages": agent_text,
        "user_messages": user_text,
        "agent_tool_calls": sum(len(m.tool_calls or []) for m in agent),
        "user_tool_calls": sum(len(m.tool_calls or []) for m in user),
        **tokens,
        "agent_cost": simulation.agent_cost,
        "user_cost": simulation.user_cost,
        "duration": round(simulation.duration, 1) if simulation.duration else None,
    }


def _write_traces(run_dir: Path, job: Job, domain: str, simulation: Any,
                  instructions: str | None, conversation: Conversation | None) -> None:
    """Writes the conversation and its outcome to separate files, so norm synthesis
    can read conversations while leaving outcomes unread."""
    messages = [
        m.model_dump(mode="json", exclude_none=True,
                     include={"role", "content", "tool_calls", "requestor", "id"})
        for m in simulation.messages
    ]
    (run_dir / "traces" / "conversations" / f"{job.id}.json").write_text(json.dumps({
        "id": job.id, "task_id": str(job.task.id), "trial": job.trial, "domain": domain,
        "client": conversation.client.name if conversation else None,
        "client_instructions": instructions,
        "messages": messages,
        "refused_messages": [e for e in conversation.events
                             if not e["passed"] and e.get("reason") != "unavailable"]
        if conversation else [],
    }, indent=2))
    (run_dir / "traces" / "outcomes" / f"{job.id}.json").write_text(json.dumps({
        "id": job.id,
        "reward": simulation.reward_info.reward if simulation.reward_info else None,
        "termination_reason": str(getattr(simulation.termination_reason, "value",
                                          simulation.termination_reason)),
        "harness_failure": conversation.harness_failure if conversation else None,
        "reward_info": simulation.reward_info.model_dump(mode="json")
        if simulation.reward_info else None,
    }, indent=2))


def _commit(path: Path) -> str | None:
    try:
        sha = subprocess.run(["git", "-C", str(path), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(path), "status", "--porcelain"],
                               capture_output=True, text=True, check=True).stdout.strip()
        return f"{sha}{'-dirty' if dirty else ''}"
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="tau2-harness", description=__doc__.splitlines()[0])
    p.add_argument("experiment", type=Path,
                   help="experiment folder; with a norms/ folder the run uses Social Harness")
    p.add_argument("--domain", default="airline")
    p.add_argument("--agent-llm", required=True)
    p.add_argument("--user-llm", required=True)
    p.add_argument("--agent-llm-args", type=json.loads, default={"temperature": 0.0})
    p.add_argument("--user-llm-args", type=json.loads, default={"temperature": 0.0})
    p.add_argument("--task-split", default=None, help="a tau2 task split, such as train or test")
    p.add_argument("--registry-tasks", action="store_true",
                   help="use tau2's registry tasks instead of the English pack's reviewed tasks")
    p.add_argument("--communicate-scorer", choices=["semantic", "substring"], default="semantic",
                   help="how communicate_info is graded: an LLM judge or substring matching")
    p.add_argument("--judge-llm", default=None,
                   help="model for both LLM graders (communicate-info and NL assertions); "
                        "default: tau2's pinned OpenAI judges")
    p.add_argument("--judge-llm-args", type=json.loads, default=None,
                   help="LLM arguments for --judge-llm, as JSON")
    p.add_argument("--task-ids", nargs="+", default=None)
    p.add_argument("--num-tasks", type=int, default=None)
    p.add_argument("--num-trials", type=int, default=1)
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--base-port", type=int, default=4401)
    p.add_argument("--max-steps", type=int, default=200,
                   help="tau2's step limit; 200 is tau2's own default")
    p.add_argument("--max-errors", type=int, default=10)
    p.add_argument("--seed", type=int, default=300)
    p.add_argument("--sharnessd", type=Path,
                   default=RESEARCH_ROOT / "social-harness" / "dist" / "main.js")
    p.add_argument("--decision-provider-model", default="jev-1.14.0",
                   help="Jev model that judges text rules; used when SHARNESS_DECISION_PROVIDER_KEY "
                        "is set. A pinned version, since the jev-latest alias moves.")
    p.add_argument("--decision-provider-min-probability", type=float, default=0.8,
                   help="an answer below this probability is unsure, which refuses the message")
    p.add_argument("--decision-provider-timeout-ms", type=int, default=15000,
                   help="time limit for one check, all retries included")
    p.add_argument("--tasks-per-daemon", type=int, default=50,
                   help="simulations a daemon serves before it restarts with fresh tokens")
    p.add_argument("--keep-databases", action="store_true",
                   help="keep each worker's database after export instead of dropping it")
    p.add_argument("--log-level", default="WARNING")
    return p.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
