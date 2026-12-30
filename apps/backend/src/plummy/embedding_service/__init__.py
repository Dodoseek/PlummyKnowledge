"""The local embedding service (ADR-043 §2-3): an internal HTTP API around one model process.

It has no database, Redis, keys or document storage and imports nothing that needs them. ONNX Runtime is
loaded only in the child process (``child.py``), so an unloaded model takes no memory.
"""
