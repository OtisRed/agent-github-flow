"""Stable entry point for the operator retry command."""

import runpy


if __name__ == "__main__":
    runpy.run_module("agf.deployment.retry", run_name="__main__")
