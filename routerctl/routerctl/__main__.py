"""`python -m routerctl`"""
import sys

from .views.cli.app import run

if __name__ == "__main__":
    sys.exit(run())
