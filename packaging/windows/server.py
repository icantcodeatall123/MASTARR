"""What mastarr-server.exe runs."""

import sys

from mastarr.__main__ import cli

if __name__ == "__main__":
    sys.exit(cli())
