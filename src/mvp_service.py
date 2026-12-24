"""Stable systemd and operator entry point for the controller."""

from agf.controller.service import _load, _lock, initialize, main, migrate_v1, run, validate_config

__all__ = ["_load", "_lock", "initialize", "main", "migrate_v1", "run", "validate_config"]


if __name__ == "__main__":
    main()
