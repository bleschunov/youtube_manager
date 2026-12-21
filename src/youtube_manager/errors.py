"""Errors a user or agent can act on; the CLI reports them without a traceback."""


class UserError(Exception):
    """A request that cannot be carried out as given."""
