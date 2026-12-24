"""Offline-by-default test guards.

Tests marked ``live`` are skipped and network access is blocked unless pytest
runs with ``--run-live``. Live runs need explicit approval and a budget.
"""

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-live",
        action="store_true",
        default=False,
        help="Run tests marked live and allow network access (approval required).",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "live: calls a live model or external service")
    if not config.getoption("--run-live") and hasattr(config.option, "block_network"):
        config.option.block_network = True


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-live"):
        return
    skip_live = pytest.mark.skip(reason="live test; rerun with --run-live after approval")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)
