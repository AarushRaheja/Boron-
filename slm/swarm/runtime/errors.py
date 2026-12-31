class Fail(Exception):
    """Stop the request with an HTTP status. Everything the request changed is rolled back."""

    def __init__(self, status: int, message: str = ""):
        super().__init__(f"{status} {message}")
        self.status, self.message = status, message
