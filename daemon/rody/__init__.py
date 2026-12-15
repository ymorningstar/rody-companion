"""Rody — local AI, voice, vision and computer-use daemon.

Engine A (the Rust/Tauri shell) owns latency; this package owns models and
state. The public entry point is :func:`rody.cli.main`.
"""

__version__ = "0.1.1"
__all__ = ["__version__"]
