from vanna.core.user.resolver import UserResolver
from vanna.core.user.models import User
from vanna.core.user.request_context import RequestContext


class SimpleUserResolver(UserResolver):
    """Simple user resolver for CLI and development.

    Returns a default user unless feishu user info is present in metadata.
    """

    async def resolve_user(self, request_context: RequestContext) -> User:
        # Check for feishu user info
        feishu_user = request_context.metadata.get("feishu_user")
        if feishu_user:
            return User(
                id=feishu_user.get("user_id", "feishu-user"),
                username=feishu_user.get("name", "feishu-user"),
            )

        # Check for email cookie (web mode)
        email = request_context.get_cookie("vanna_email")
        if email:
            return User(id=email, username=email.split("@")[0], email=email)

        # Default user for CLI mode
        return User(id="default", username="user", group_memberships=["users"])
