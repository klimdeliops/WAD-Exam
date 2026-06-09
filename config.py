import os
from urllib.parse import urlparse

def _parse_db_url(url):
    """Разбирает DATABASE_URL вида postgresql://user:pass@host:port/db"""
    p = urlparse(url)
    return {
        'host':     p.hostname or 'localhost',
        'port':     str(p.port or 5432),
        'user':     p.username or 'postgres',
        'password': p.password or '',
        'db':       p.path.lstrip('/').split('?')[0],
    }

_db_url = os.environ.get('DATABASE_URL', '')
_db = _parse_db_url(_db_url) if _db_url else {}

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')

    # PostgreSQL — берётся из DATABASE_URL (хостинг) или отдельных переменных (локально)
    PG_HOST     = _db.get('host',     os.environ.get('PG_HOST',     'localhost'))
    PG_PORT     = _db.get('port',     os.environ.get('PG_PORT',     '5432'))
    PG_USER     = _db.get('user',     os.environ.get('PG_USER',     'postgres'))
    PG_PASSWORD = _db.get('password', os.environ.get('PG_PASSWORD', 'password123'))
    PG_DB       = _db.get('db',       os.environ.get('PG_DB',       'library'))

    UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'static', 'covers')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024
    ALLOWED_MIMETYPES = {'image/jpeg', 'image/png', 'image/gif', 'image/webp'}

    PER_PAGE = 10
