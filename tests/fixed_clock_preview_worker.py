"""Replay the actual forecast worker at the UTC instant chosen by its test."""
from datetime import datetime, timezone
import sys

from fyp_replay_api import preview_worker


if __name__ == '__main__':
    instant = datetime.fromisoformat(sys.argv.pop(1))
    assert instant.tzinfo == timezone.utc
    preview_worker.utc_now = lambda: instant
    preview_worker.main()
