"""Compare the exact private PG directory even when Windows GUC bytes use ACP."""
import os
from pathlib import Path

def read_directory_bytes(django_connection):
    # PG's Windows path GUC can contain ACP bytes even in a UTF8 database.
    # Fetch bytes through libpq; do not change database/client text encodings.
    # https://www.psycopg.org/psycopg3/docs/api/pq.html
    from psycopg.pq import ExecStatus
    django_connection.ensure_connection()
    result=django_connection.connection.pgconn.exec_(b'SHOW data_directory')
    if result.status!=ExecStatus.TUPLES_OK or result.ntuples!=1:
        raise RuntimeError('Could not confirm the private PostgreSQL directory.')
    return result.get_value(0,0)


def matches_private_directory(raw, expected):
    for encoding in (['utf-8','mbcs'] if os.name=='nt' else ['utf-8']):
        try:
            if Path(raw.decode(encoding)).resolve()==Path(expected).resolve():return True
        except (UnicodeDecodeError,ValueError,OSError):continue
    return False
