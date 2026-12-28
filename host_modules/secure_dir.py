"""Private diagnostic directories, shared by debug_info and diag_collect.

This module imports nothing from the host service, so either of them can import it at the top
without the debug_info <-> diag_collect cycle, and it does not pull in swsscommon or D-Bus.
"""

import os


def prepare(directory):
    """Keep diagnostic storage private and reject substituted directories."""
    try:
        os.mkdir(directory, mode=0o700)
    except FileExistsError:
        pass
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(descriptor).st_uid != os.geteuid():
            raise PermissionError("Artifact directory has an unexpected owner")
        # Validated directory: owner-only traversal requires execute permission.
        # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions
        os.fchmod(descriptor, 0o700)
    finally:
        os.close(descriptor)
