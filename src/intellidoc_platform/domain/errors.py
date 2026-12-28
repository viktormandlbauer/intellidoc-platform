"""Errors that use cases report to their callers.

Each error has a stable, machine-readable ``code``. The inbound adapters map error classes to
transport status codes (see ``adapters/inbound/http/errors.py``).
"""


class DomainError(Exception):
    """Base class for expected errors of the domain and the use cases."""

    code = "error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class InvalidValue(DomainError):
    """A value violates a domain rule, e.g. a malformed username or a too short password."""

    code = "validation_error"


class AuthenticationFailed(DomainError):
    """The request carries no valid credential (REQ-AUT-2)."""

    code = "unauthenticated"

    def __init__(self, message: str = "Authentication required.") -> None:
        super().__init__(message)


class InvalidCredentials(AuthenticationFailed):
    """A login failed. Unknown username, inactive user and wrong password are indistinguishable."""

    code = "invalid_credentials"

    def __init__(self) -> None:
        super().__init__("Invalid username or password.")


class Forbidden(DomainError):
    """The Principal's role does not permit the operation (REQ-ACL-3)."""

    code = "forbidden"


class NotFound(DomainError):
    """The resource does not exist or its existence is not disclosed to the Principal."""

    code = "not_found"


class Conflict(DomainError):
    """The operation conflicts with the current state."""

    code = "conflict"


class UsernameTaken(Conflict):
    """Another user already has this username (case-insensitive)."""

    code = "username_taken"

    def __init__(self) -> None:
        super().__init__("The username is already taken.")


class LastGlobalAdmin(Conflict):
    """The operation would leave no active Global Admin (REQ-USR-3, AC-2.4)."""

    code = "last_global_admin"

    def __init__(self) -> None:
        super().__init__("The last active Global Admin cannot be deactivated or demoted.")


class RepositoryNameTaken(Conflict):
    """Another active repository already has this name (case-insensitive, REQ-REP-1, AC-3.2)."""

    code = "repository_name_taken"

    def __init__(self) -> None:
        super().__init__("An active repository with this name already exists.")


class DocumentTooLarge(DomainError):
    """An upload exceeds the configured maximum size (REQ-DOC-1, AC-5.3)."""

    code = "document_too_large"

    def __init__(self, max_bytes: int) -> None:
        super().__init__(f"The document exceeds the maximum size of {max_bytes} bytes.")


class UnsupportedDocument(DomainError):
    """An upload is not a PDF that opens without a password (REQ-DOC-2, AC-5.2)."""

    code = "unsupported_document"

    def __init__(self) -> None:
        super().__init__("The file is not a valid PDF, or it cannot be opened without a password.")


class ServiceUnavailable(DomainError):
    """A service the operation depends on, e.g. the database, cannot be reached."""

    code = "service_unavailable"


class BootstrapNotConfigured(DomainError):
    """No Global Admin exists and no bootstrap credentials are configured (REQ-USR-1)."""

    code = "bootstrap_not_configured"

    def __init__(self) -> None:
        super().__init__(
            "No Global Admin exists and no bootstrap credentials are configured; "
            "set INTELLIDOC_BOOTSTRAP_ADMIN_USERNAME and INTELLIDOC_BOOTSTRAP_ADMIN_PASSWORD."
        )
