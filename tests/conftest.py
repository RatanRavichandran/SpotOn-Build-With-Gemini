class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _warm_credentials_for_live_tests(request):
    """The deployed backend loads credentials at start-up (agents.checker.agent.warm_up); do the
    same once before live tests so they time a statement, not the first token fetch."""
    if any(item.get_closest_marker("live") for item in request.session.items):
        from agents.checker.agent import warm_up
        from config.settings import settings

        if settings.project:
            warm_up(settings)
