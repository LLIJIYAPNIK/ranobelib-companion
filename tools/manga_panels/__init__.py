"""Local offline toolkit for AI manga panel detection and Guided View preview.

Runs locally on a GPU workstation (e.g. RTX 3070) against exported CBZ archives,
producing compact normalized JSON panel layouts and an interactive local HTML preview.
ML dependencies (PyTorch, transformers, etc.) live in an isolated ``.venv-ml`` and are
never imported by the web server.
"""
