import pytest

from win_agent import powershell as P


@pytest.fixture
def demo_backend():
    """Install the canned DemoBackend for the duration of a test."""
    P.set_backend(P.DemoBackend())
    yield P.DemoBackend()
    P.set_backend(None)


@pytest.fixture
def fake_backend():
    """Factory: install a backend that returns canned results by command substring."""
    created = []

    def _make(mapping):
        def fn(command, shell, timeout):
            for needle, out in mapping.items():
                if needle in command:
                    return P.CommandResult(command, 0, out, "")
            return P.CommandResult(command, 0, "", "")

        P.set_backend(fn)
        created.append(fn)
        return fn

    yield _make
    P.set_backend(None)
