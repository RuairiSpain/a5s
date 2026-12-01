"""Developer helper: python tests/run_walk.py azpane-network [-v]"""

import asyncio
import sys

from walk import walk_package

from azpane.plugins import load_plugins


async def main(package: str) -> None:
    registry = load_plugins([package])
    errors, seen = await walk_package(registry)
    for path, view in seen.items():
        if "-v" in sys.argv:
            rows = getattr(view, "rows", None)
            extra = f"{len(rows)} rows {[r.cells for r in rows[:2]]}" if rows is not None else ""
            print(path, type(view).__name__, extra[:150])
    print(f"{len(seen)} views, {len(errors)} errors; problems: {registry.problems[:0]}")
    print("\n".join(errors[:30]))


asyncio.run(main(sys.argv[1]))
