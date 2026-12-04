import pytest

from canmon.database import VehicleDatabase


@pytest.fixture(scope="session")
def db():
    return VehicleDatabase()
