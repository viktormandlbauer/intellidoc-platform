"""Access policy: which Principal may do what (requirements.md §2, REQ-ACL-3)."""

from intellidoc_platform.domain.errors import Forbidden
from intellidoc_platform.domain.users import Principal


def ensure_can_manage_users(principal: Principal) -> None:
    """Only a Global Admin creates, reads, lists, updates and deactivates users (REQ-USR-2, -3)."""
    if not principal.is_global_admin:
        raise Forbidden("Only a Global Admin can manage users.")
