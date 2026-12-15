"""Allow execution via `python -m ts_gap_doctor`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
