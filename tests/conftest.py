import pytest

from helpers import Peer


@pytest.fixture
def peers():
    created = []

    def make(*args, **kwargs):
        p = Peer(*args, **kwargs)
        created.append(p)
        return p

    yield make
    for p in created:
        p.engine.stop()
