import os

import pytest


def pytest_configure(config: pytest.Config) -> None:
    """Use synchronous=OFF for offline test runs to speed SQLite WAL I/O."""
    del config
    os.environ.setdefault("RADIO_DB_SYNC_OFF", "1")
