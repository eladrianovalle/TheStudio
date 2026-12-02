from __future__ import annotations

try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        raise SystemExit(
            "Studio needs the 'tomli' package on Python 3.10. "
            "Install it with: python -m pip install tomli  (or upgrade to Python 3.11+)."
        )

__all__ = ["tomllib"]
