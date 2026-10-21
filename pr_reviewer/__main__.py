import argparse
import fcntl
import json
import logging
import signal
import sys
import threading
from pathlib import Path

from . import gh
from . import digest, feedback
from .config import DEFAULT_CONFIG_PATH, load_config
from .poller import poll_once
from .state import State, to_iso, utc_now
from .ui.server import serve
from .ui.service import ReviewService
from .ui.store import UiStore
from .worker import MANUAL_COMMENT_ID, Worker

log = logging.getLogger("pr_reviewer")

WORKER_IDLE_SECONDS = 5
FEEDBACK_INTERVAL_SECONDS = 30 * 60
LOCKED_COMMANDS = {"run", "once", "enqueue"}


def acquire_process_lock(data_dir: Path):
    data_dir.mkdir(parents=True, exist_ok=True)
    handle = (data_dir / "pr-reviewer.lock").open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def run_daemon(config, state: State) -> None:
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    worker = Worker(config, state)
    worker.notify_interrupted(state.fail_interrupted_jobs())
    state.set_status("started_at", to_iso(utc_now()))
    state.set_status("running_job", None)

    ui_store = UiStore(config.data_dir / "state.db")

    def feedback_loop() -> None:
        while not stop.wait(60):
            try:
                feedback.collect(config, state.query, state.execute)
                state.set_status("last_feedback_at", to_iso(utc_now()))
                digest.generate_if_due(ui_store, config)
            except Exception:
                log.exception("falha inesperada na coleta de feedback ou no resumo")
            stop.wait(FEEDBACK_INTERVAL_SECONDS - 60)

    def poll_loop() -> None:
        while not stop.is_set():
            try:
                poll_once(config, state)
            except Exception:
                log.exception("falha inesperada no poll")
            stop.wait(config.poll_interval_seconds)

    threading.Thread(target=poll_loop, name="poller", daemon=True).start()
    threading.Thread(target=feedback_loop, name="feedback", daemon=True).start()
    log.info("pr-reviewer rodando: %d repos, poll a cada %ss",
             len(config.repos), config.poll_interval_seconds)

    while not stop.is_set():
        try:
            if worker.run_next():
                continue
        except Exception:
            log.exception("falha inesperada no worker")
        stop.wait(WORKER_IDLE_SECONDS)
    log.info("pr-reviewer parado")


def enqueue_manual(config, state: State, repo: str, pr: int, dry_run: bool, force: bool) -> int:
    if config.repo(repo) is None:
        log.error("repo %s não está no config", repo)
        return 1
    job_id = state.enqueue_job(repo, pr, MANUAL_COMMENT_ID)
    if job_id is None:
        log.error("%s#%s já tem job na fila ou rodando", repo, pr)
        return 1
    job = state.claim_job(job_id)
    Worker(config, state, dry_run=dry_run, force=force).process(job)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pr_reviewer")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="daemon: poll + worker")
    once = commands.add_parser("once", help="um ciclo de poll e processa a fila")
    once.add_argument("--dry-run", action="store_true")
    commands.add_parser("status", help="estado da fila, reviews recentes e rate limit")
    enqueue = commands.add_parser("enqueue", help="revisa um PR sem comentário de gatilho")
    enqueue.add_argument("repo")
    enqueue.add_argument("pr", type=int)
    enqueue.add_argument("--dry-run", action="store_true")
    enqueue.add_argument("--force", action="store_true",
                         help="ignora 1 review por SHA e cooldown (limite diário e tamanho continuam)")
    ui = commands.add_parser("ui", help="interface local para review manual (nunca publica sozinha)")
    ui.add_argument("--port", type=int, default=8787)
    ui.add_argument("--no-browser", action="store_true")
    reset = commands.add_parser("reset-cursor", help="reinicia o cursor de poll para agora")
    reset.add_argument("repo", nargs="?")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(threadName)s %(message)s")
    config = load_config(args.config)
    if args.command in LOCKED_COMMANDS:
        lock = acquire_process_lock(config.data_dir)
        if lock is None:
            log.error("outro pr_reviewer já está rodando (daemon?). Pare com "
                      "`systemctl --user stop pr-reviewer` antes de rodar %s.", args.command)
            return 1
    if args.command == "ui":
        serve(ReviewService(config, UiStore(config.data_dir / "state.db")), args.port,
              open_browser=not args.no_browser)
        return 0
    state = State(config.data_dir / "state.db")

    if args.command == "run":
        run_daemon(config, state)
    elif args.command == "once":
        poll_once(config, state, dry_run=args.dry_run)
        if not args.dry_run:
            worker = Worker(config, state)
            while worker.run_next():
                pass
    elif args.command == "status":
        summary = state.summary()
        summary["rate_limit"] = gh.api("rate_limit")["resources"]["core"]
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    elif args.command == "enqueue":
        return enqueue_manual(config, state, args.repo, args.pr, args.dry_run, args.force)
    elif args.command == "reset-cursor":
        for repo in config.repos:
            if args.repo in (None, repo.name):
                state.set_cursor(repo.name, to_iso(utc_now()))
                log.info("cursor de %s reiniciado", repo.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
