"""Supported storage version, shared by repositories and snapshot transport."""
SCHEMA_VERSION = 10


def read_schema_version(connection):
    exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='schema_metadata' AND type='table'").fetchone()
    row = connection.execute("SELECT value FROM schema_metadata WHERE key='schema_version'").fetchone() if exists else None
    if row is None:
        return 0
    try:
        version = int(row[0])
    except (TypeError, ValueError):
        raise ValueError("Invalid RFQ database schema version; refusing to modify it") from None
    if version < 0:
        raise ValueError("Invalid RFQ database schema version")
    return version


def require_supported_schema(version, maximum=None):
    maximum = SCHEMA_VERSION if maximum is None else maximum
    if version > maximum:
        raise ValueError(f"Database schema {version} is newer than this application (supports {maximum}); update the application before opening or publishing it")
