"""Stable source-mode entry point used by run.bat and Windows autostart."""

from app.main import main


if __name__ == "__main__":
    raise SystemExit(main())
