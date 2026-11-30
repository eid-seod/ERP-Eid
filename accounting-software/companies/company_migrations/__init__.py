"""Versioned migrations for isolated company SQLite databases."""
from .version001 import upgrade as upgrade_v1
from .version002 import VERSION, upgrade as upgrade_v2


def upgrade(connection):
    """Apply all known company migrations in order."""
    upgrade_v1(connection)
    upgrade_v2(connection)


__all__ = ["VERSION", "upgrade"]
