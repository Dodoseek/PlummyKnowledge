"""``python -m plummy.check_config [--no-database]``: exit 0 if the configuration is valid, otherwise 1.

``--no-database`` checks everything but the connection with the database role of the process (the upgrade
preflight, ADR-041 §5). The error message never contains secret values.
"""

import sys

from plummy.main import check_configuration

if __name__ == "__main__":
    args = sys.argv[1:]
    if args not in ([], ["--no-database"]):
        print("usage: python -m plummy.check_config [--no-database]", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(check_configuration(database=not args))
