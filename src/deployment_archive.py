"""Stable entry point for the archive helper."""

import runpy


if __name__ == "__main__":
    runpy.run_module("agf.deployment.archive", run_name="__main__")
