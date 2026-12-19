"""routerctl: a command-line client for the MCP router and the sandbox server behind it.

Three layers, and nothing imports "upward":

  models/        talk to the router: the MCP transport, the router's own tools, the sandbox tools
  controllers/   commands: plain parameters in, a Result out, never print and never read the terminal
  views/         turn user input into controller calls and Results into output (the CLI today)
"""

__version__ = "0.1.0"
