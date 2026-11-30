"""Allow ``python -m creative_studio``."""

from creative_studio.app.main import main

if __name__ == "__main__":
    raise SystemExit(main())
