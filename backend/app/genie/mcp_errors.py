"""Safe errors for the Genie MCP client. Messages never include credentials."""


class GenieMcpError(Exception):
    """A Genie MCP client operation failed."""


class GenieMcpAuthError(GenieMcpError):
    """The forwarded JWT was missing, invalid, or expired."""


class GenieMcpTimeoutError(GenieMcpError):
    """The MCP server did not respond before the client timeout."""


class GenieMcpConnectionError(GenieMcpError):
    """The MCP server could not be reached, or the session closed."""


class GenieMcpProtocolError(GenieMcpError):
    """The MCP server returned a protocol or tool error."""
