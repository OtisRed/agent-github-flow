"""Stable entry point for the versioned controller executor."""

import runpy


if __name__ == "__main__":
    runpy.run_module("agf.deployment.controller_executor", run_name="__main__")
