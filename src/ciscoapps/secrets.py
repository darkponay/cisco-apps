"""The errors about passwords. The passwords themselves are set on the pages and kept in the database
(store.secret): never in a file, nor in the environment.
"""

from __future__ import annotations


class SecretError(Exception):
    """A password is missing."""


class SecretRefused(Exception):
    """CUCM refused a password. Every refused attempt counts toward the account's lockout, so it is not sent again
    before soap.AuthGuard's pause has passed (see `retry_in` on soap.CucmAuthError)."""
