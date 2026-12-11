"""TransactionGuard adapter for an exclusively owned, in-memory tool environment."""
from contextlib import contextmanager
from copy import deepcopy


class ObjectTransaction:
    """The embedding host locks a session across execute and supplies pure accessors.

    A branch receives a deep copy; only the accepted copy is installed. Direct mode
    executes the identical tool implementation against the original object.
    """
    def __init__(self, current, install, rows):
        self.current,self.install,self.rows = current,install,rows
        self.branch = None

    def state(self):
        return self.branch if self.branch is not None else self.current()

    def snapshot(self):
        return deepcopy(self.rows(self.state()))

    @contextmanager
    def transaction(self):
        if self.branch is not None:
            raise RuntimeError("Nested object transaction")
        self.branch = deepcopy(self.current())
        try:
            yield
            self.install(self.branch)
        finally:
            self.branch = None
