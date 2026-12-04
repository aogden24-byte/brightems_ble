"""Fixtures for the Home Assistant tests."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def bluetooth_mocked(mock_bluetooth):
    yield
