"""Local-only web UI for the divvy tax tracker.

The UI reuses ``cgt.load_trades``, ``cgt.run`` and ``cgt.fy_summary``.
It does not reimplement capital-gains maths.
"""

__all__ = ["csv_import", "report", "server"]
