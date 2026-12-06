class InMemoryHealthProbe:
    """Reports whatever ``healthy`` is set to; for tests."""

    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy

    def check(self) -> bool:
        return self.healthy
