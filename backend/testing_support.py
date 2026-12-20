"""Connection-target checks shared by opt-in PostgreSQL test fixtures."""
import re
from sqlalchemy.engine import make_url


def validate_postgresql_test_url(value, key):
    try:
        url = make_url(value)
        valid = (url.get_backend_name() == 'postgresql' and
                 re.search(r'(^|[_-])test([_-]|$)', url.database or '') is not None and
                 set(url.query) <= {'sslmode', 'connect_timeout', 'application_name'})
        if valid:
            args, kwargs = url.get_dialect()().create_connect_args(url)
            valid = not args and kwargs.get('dbname', kwargs.get('database')) == url.database
    except Exception:
        valid = False
    if not valid:
        raise RuntimeError(f'{key} requires an explicit disposable PostgreSQL test database')
    return url
