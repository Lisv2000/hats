"""HATS entry point: bootstrap config, logging and state store (stage 1).

Usage:
    python -m hats.main --config config/default.yaml --store data/state.sqlite --log logs/hats.log
"""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from hats.core.clock import SystemClock
from hats.core.config import AppConfig, Secrets, load_config, load_secrets
from hats.core.logging import log_event, setup_logging
from hats.storage.store import StateStore


@dataclass
class Runtime:
    config: AppConfig
    secrets: Secrets
    store: StateStore
    logger: logging.Logger


def bootstrap(
    config_path: str | Path,
    store_path: str | Path,
    *,
    log_file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Runtime:
    cfg = load_config(config_path, env=env)
    secrets = load_secrets(env)
    logger = setup_logging(level="INFO", log_file=log_file, service="hats", secret_token=secrets.token)
    store = StateStore(store_path)
    store.save_config_version(cfg.version(), SystemClock().now(), cfg.model_dump(mode="json"))
    store.append_event(
        "app.bootstrap",
        {"mode": cfg.trading.mode, "version": cfg.version(), "instrument": cfg.trading.instrument},
    )
    log_event(
        logger,
        "app.bootstrap",
        mode=cfg.trading.mode,
        version=cfg.version(),
        instrument=cfg.trading.instrument,
    )
    return Runtime(config=cfg, secrets=secrets, store=store, logger=logger)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HATS bootstrap (PAPER by default)")
    parser.add_argument("--config", default="config/default.yaml")
    parser.add_argument("--store", default="data/state.sqlite")
    parser.add_argument("--log", default=None)
    args = parser.parse_args(argv)

    rt = bootstrap(args.config, args.store, log_file=args.log)
    summary = {
        "mode": rt.config.trading.mode,
        "instrument": rt.config.trading.instrument,
        "config_version": rt.config.version(),
        "entry_timeframe": rt.config.timeframes.entry.value,
        "confirmation_timeframe": rt.config.timeframes.confirmation.value,
        "schema_version": rt.store.schema_version(),
        "journal_mode": rt.store.journal_mode(),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    rt.store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
