"""Stable entry point for the attestation helper."""

import runpy


if __name__ == "__main__":
    runpy.run_module("agf.deployment.attestation", run_name="__main__")
