import pytest

from costengine import generator, ingest
from costengine.store import BillingStore


@pytest.fixture(scope="session")
def demo():
    return generator.generate()


@pytest.fixture(scope="session")
def store(demo):
    return BillingStore(ingest.normalize(demo[0])[0])
