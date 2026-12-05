"""win-agent: a remote MCP tool server for debugging a Windows PC.

It is *not* an agent. It is an SSH-like endpoint that exposes structured
Windows-debugging tools (plus a raw ``run_command`` escape hatch) to an
external agent over MCP. Start it, point your MCP client at it, debug, then
shut it down.
"""

__version__ = "0.3.0"
