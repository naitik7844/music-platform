"""Entry point: `python -m app.worker` (add `--once` to drain the queue and exit)."""

from __future__ import annotations

import argparse
import asyncio
import logging

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.runtime import build_runtime
from app.worker.runner import Worker

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.worker",
        description="Music Platform media worker: HLS transcoding, waveform and download copies.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Process queued and stale jobs until the queue is empty, then exit.",
    )
    parser.add_argument(
        "--max-jobs",
        type=int,
        default=None,
        help="With --once, stop after processing this many jobs.",
    )
    return parser


async def _run(*, once: bool, max_jobs: int | None) -> int:
    settings = get_settings()
    runtime = build_runtime(settings)
    try:
        worker = Worker(runtime)
        if once:
            outcomes = await worker.run_until_idle(max_jobs=max_jobs)
            failed = sum(1 for outcome in outcomes if outcome.status == "failed")
            retried = sum(1 for outcome in outcomes if outcome.status == "retry_scheduled")
            logger.info(
                "Worker queue drained",
                extra={
                    "extra_fields": {
                        "processed": len(outcomes),
                        "failed": failed,
                        "retry_scheduled": retried,
                    }
                },
            )
            return 0
        await worker.run_forever()
        return 0
    finally:
        await runtime.aclose()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level)
    return asyncio.run(_run(once=args.once, max_jobs=args.max_jobs))


if __name__ == "__main__":
    raise SystemExit(main())
