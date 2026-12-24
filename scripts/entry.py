"""Run from any directory, ignoring third-party PYTHONPATH entries."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from op1.cli import main

raise SystemExit(main())
