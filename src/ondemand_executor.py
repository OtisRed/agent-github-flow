"""Stable entry point for the project executor."""

import runpy


if __name__ == "__main__":
    runpy.run_module("agf.deployment.project_executor", run_name="__main__")
