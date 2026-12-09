"""Shared fixtures. Every test here runs with Docker stopped."""
from __future__ import annotations

import pytest


@pytest.fixture(scope="session")
def prefect_harness():
    """A temporary local Prefect server and database for the whole session.

    Session-scoped because starting it costs a few seconds. It is NOT the
    project's Prefect server: nothing reaches the services in compose.yaml.
    """
    from prefect.testing.utilities import prefect_test_harness

    with prefect_test_harness():
        yield
