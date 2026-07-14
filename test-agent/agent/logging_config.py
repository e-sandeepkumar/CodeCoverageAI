"""Central logging setup. Every module uses `logging.getLogger(__name__)`;
nothing in the agent package calls print()."""
from __future__ import annotations

import logging
import sys
from pathlib import Path


def configure_logging(level: str = "INFO", file: str | None = None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if file:
        Path(file).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(file))

    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )

    # Quiet noisy third-party loggers unless we're in DEBUG.
    if level.upper() != "DEBUG":
        for noisy in ("httpx", "httpcore", "urllib3", "git"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
