import os
import hashlib
import csv
import io
from datetime import datetime, date, timedelta
from functools import wraps

import bleach
import markdown
import psycopg2
import psycopg2.extras
from flask import (Flask, render_template, request, redirect, url_for,
                   flash, session, send_file, abort, g)
from flask_login import (LoginManager, UserMixin, login_user, logout_user,
                         login_required, current_user)
from werkzeug.security import generate_password_hash, check_password_hash

from config import Config

app = Flask(__name__)
app.config.from_object(Config)

login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Для выполнения данного действия необходимо пройти процедуру аутентификации'
login_manager.login_message_category = 'warning'

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def get_db():
    if 'db' not in g:
        g.db = psycopg2.connect(
            host=app.config['PG_HOST'],
            port=app.config['PG_PORT'],
            user=app.config['PG_USER'],
            password=app.config['PG_PASSWORD'],
            dbname=app.config['PG_DB'],
        )
    return g.db


@app.teardown_appcontext
def close_db(error):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def query_db(sql, args=(), one=False):
    db = get_db()
    with db.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, args)
        rv = cur.fetchone() if one else cur.fetchall()
    return rv


def execute_db(sql, args=(), returning=False):
    db = get_db()
    with db.cursor() as cur:
        cur.execute(sql, args)
        if returning:
            row = cur.fetchone()
            db.commit()
            return row[0] if row else None
        db.commit()


# ---------------------------------------------------------------------------
# User model
# ---------------------------------------------------------------------------

class User(UserMixin):
    def __init__(self, data):
        self.id = data['id']
        self.login = data['login']
        self.password_hash = data['password_hash']
        self.last_name = data['last_name']
        self.first_name = data['first_name']
        self.middle_name = data.get('middle_name') or ''
        self.role_id = data['role_id']
        self.role_name = data.get('role_name', '')

    @property
    def full_name(self):
        parts = [self.last_name, self.first_name]
        if self.middle_name:
            parts.append(self.middle_name)
        return ' '.join(parts)

    @property
    def is_admin(self):
        return self.role_id == 1

    @property
    def is_moderator(self):
        return self.role_id == 2

    @property
    def can_edit(self):
        return self.role_id in (1, 2)


@login_manager.user_loader
def load_user(user_id):
    row = query_db(
        'SELECT u.*, r.name AS role_name FROM users u '
        'JOIN roles r ON u.role_id = r.id WHERE u.id = %s',
        (user_id,), one=True
    )
    return User(row) if row else None


# ---------------------------------------------------------------------------
# Access decorators
# ---------------------------------------------------------------------------

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated:
            flash('Для выполнения данного действия необходимо пройти процедуру аутентификации', 'warning')
            return redirect(url_for('login', next=request.url))
        if not current_user.is_admin:
            flash('У вас недостаточно прав для выполнения данного действия', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated


def editor_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated:
            flash('Для выполнения данного действия необходимо пройти процедуру аутентификации', 'warning')
            return redirect(url_for('login', next=request.url))
        if not current_user.can_edit:
            flash('У вас недостаточно прав для выполнения данного действия', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

ALLOWED_TAGS = list(bleach.sanitizer.ALLOWED_TAGS) + [
    'p', 'pre', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'ul', 'ol', 'li', 'blockquote', 'hr', 'br',
    'table', 'thead', 'tbody', 'tr', 'th', 'td',
    'img', 'code', 'del', 's',
]
ALLOWED_ATTRS = dict(bleach.sanitizer.ALLOWED_ATTRIBUTES)
ALLOWED_ATTRS['img'] = ['src', 'alt', 'title']
ALLOWED_ATTRS['a'] = ['href', 'title', 'rel']


def sanitize(text):
    return bleach.clean(text, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRS)


def md_to_html(text):
    raw_html = markdown.markdown(text, extensions=['extra', 'nl2br'])
    return sanitize(raw_html)


def md5_file(stream):
    h = hashlib.md5()
    stream.seek(0)
    for chunk in iter(lambda: stream.read(8192), b''):
        h.update(chunk)
    stream.seek(0)
    return h.hexdigest()


def save_cover(file, book_id):
    mime = file.mimetype
    if mime not in app.config['ALLOWED_MIMETYPES']:
        raise ValueError('Недопустимый тип файла')
    hash_val = md5_file(file.stream)

    existing = query_db('SELECT id, filename FROM covers WHERE md5_hash = %s', (hash_val,), one=True)
    if existing:
        db = get_db()
        with db.cursor() as cur:
            cur.execute('UPDATE covers SET book_id = %s WHERE id = %s', (book_id, existing['id']))
        db.commit()
        return existing['id']

    ext = mime.split('/')[-1].replace('jpeg', 'jpg')
    cover_id = execute_db(
        'INSERT INTO covers (filename, mime_type, md5_hash, book_id) VALUES (%s, %s, %s, %s) RETURNING id',
        ('tmp', mime, hash_val, book_id), returning=True
    )
    filename = f'{cover_id}.{ext}'
    db = get_db()
    with db.cursor() as cur:
        cur.execute('UPDATE covers SET filename = %s WHERE id = %s', (filename, cover_id))
    db.commit()

    file.stream.seek(0)
    file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
    return cover_id


# ---------------------------------------------------------------------------
# Visit history helpers (variant 4)
# ---------------------------------------------------------------------------

def record_visit(book_id):
    user_id = current_user.id if current_user.is_authenticated else None

    if user_id:
        today_start = datetime.combine(date.today(), datetime.min.time())
        row = query_db(
            'SELECT COUNT(*) AS cnt FROM visit_history '
            'WHERE book_id = %s AND user_id = %s AND visited_at >= %s',
            (book_id, user_id, today_start), one=True
        )
        if row and row['cnt'] >= 10:
            return

    execute_db(
        'INSERT INTO visit_history (book_id, user_id) VALUES (%s, %s)',
        (book_id, user_id)
    )

    recent = session.get('recent_books', [])
    if book_id in recent:
        recent.remove(book_id)
    recent.insert(0, book_id)
    session['recent_books'] = recent[:5]


# ---------------------------------------------------------------------------
# Routes: auth
# ---------------------------------------------------------------------------

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    if request.method == 'POST':
        login_val = request.form.get('login', '').strip()
        password = request.form.get('password', '')
        remember = bool(request.form.get('remember'))
        row = query_db(
            'SELECT u.*, r.name AS role_name FROM users u '
            'JOIN roles r ON u.role_id = r.id WHERE u.login = %s',
            (login_val,), one=True
        )
        if row and check_password_hash(row['password_hash'], password):
            user = User(row)
            login_user(user, remember=remember)
            next_page = request.args.get('next')
            return redirect(next_page or url_for('index'))
        flash('Невозможно аутентифицироваться с указанными логином и паролем', 'danger')
    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(request.referrer or url_for('index'))


# ---------------------------------------------------------------------------
# Routes: main page
# ---------------------------------------------------------------------------

SORT_OPTIONS = {
    'year_desc':     ('b.year DESC',                    'Год (новые)'),
    'year_asc':      ('b.year ASC',                     'Год (старые)'),
    'title_asc':     ('b.title ASC',                    'Название А–Я'),
    'title_desc':    ('b.title DESC',                   'Название Я–А'),
    'rating_desc':   ('avg_rating DESC NULLS LAST',     'Рейтинг ↓'),
    'rating_asc':    ('avg_rating ASC NULLS LAST',      'Рейтинг ↑'),
    'reviews_desc':  ('review_count DESC',              'Рецензии ↓'),
    'reviews_asc':   ('review_count ASC',               'Рецензии ↑'),
}


def _get_books_context():
    """Общая логика фильтрации/сортировки — используется и обычным роутом, и AJAX-фрагментом."""
    page      = request.args.get('page', 1, type=int)
    q         = request.args.get('q', '').strip()
    genre_id  = request.args.get('genre', '').strip()
    year_from = request.args.get('year_from', '').strip()
    year_to   = request.args.get('year_to', '').strip()
    sort_key  = request.args.get('sort', 'year_desc')
    if sort_key not in SORT_OPTIONS:
        sort_key = 'year_desc'
    order_sql, _ = SORT_OPTIONS[sort_key]

    per_page = app.config['PER_PAGE']
    offset   = (page - 1) * per_page

    conditions, params = [], []
    if q:
        conditions.append("(b.title ILIKE %s OR b.author ILIKE %s)")
        like = f'%{q}%'
        params += [like, like]
    if genre_id:
        conditions.append("b.id IN (SELECT book_id FROM book_genres WHERE genre_id = %s)")
        params.append(genre_id)
    if year_from:
        conditions.append("b.year >= %s")
        params.append(year_from)
    if year_to:
        conditions.append("b.year <= %s")
        params.append(year_to)

    where = ('WHERE ' + ' AND '.join(conditions)) if conditions else ''
    base_sql = f'''
        SELECT b.*,
            STRING_AGG(DISTINCT g.name, ', ' ORDER BY g.name) AS genres,
            ROUND(AVG(r.rating)::numeric, 1) AS avg_rating,
            COUNT(DISTINCT r.id) AS review_count,
            c.filename AS cover_filename
        FROM books b
        LEFT JOIN book_genres bg ON b.id = bg.book_id
        LEFT JOIN genres g ON bg.genre_id = g.id
        LEFT JOIN reviews r ON b.id = r.book_id
        LEFT JOIN covers c ON b.id = c.book_id
        {where}
        GROUP BY b.id, c.filename
    '''

    total_row = query_db(f'SELECT COUNT(*) AS cnt FROM ({base_sql}) AS sub', tuple(params), one=True)
    total = total_row['cnt'] if total_row else 0
    total_pages = max(1, (total + per_page - 1) // per_page)

    books = query_db(
        f'{base_sql} ORDER BY {order_sql} LIMIT %s OFFSET %s',
        tuple(params) + (per_page, offset)
    )
    all_genres = query_db('SELECT * FROM genres ORDER BY name')

    return dict(
        books=books, page=page, total_pages=total_pages,
        all_genres=all_genres, sort_options=SORT_OPTIONS,
        q=q, genre_id=genre_id, year_from=year_from, year_to=year_to, sort_key=sort_key,
    )


@app.route('/')
def index():
    ctx = _get_books_context()

    # AJAX-запрос — возвращаем только фрагмент таблицы
    if request.args.get('_fragment'):
        return render_template('_books_table.html', **ctx)

    # Популярные книги за последние 3 месяца
    three_months_ago = datetime.now() - timedelta(days=90)
    popular = query_db(
        '''SELECT b.id, b.title, COUNT(vh.id) AS views,
            c.filename AS cover_filename
           FROM visit_history vh
           JOIN books b ON vh.book_id = b.id
           LEFT JOIN covers c ON b.id = c.book_id
           WHERE vh.visited_at >= %s
           GROUP BY b.id, b.title, c.filename
           ORDER BY views DESC
           LIMIT 5''',
        (three_months_ago,)
    )

    # Недавно просмотренные (из сессии)
    recent_ids = session.get('recent_books', [])
    recent_books = []
    if recent_ids:
        placeholders = ','.join(['%s'] * len(recent_ids))
        rows = query_db(
            f'SELECT b.id, b.title, c.filename AS cover_filename '
            f'FROM books b LEFT JOIN covers c ON b.id = c.book_id '
            f'WHERE b.id IN ({placeholders})',
            tuple(recent_ids)
        )
        id_to_book = {r['id']: r for r in rows}
        recent_books = [id_to_book[bid] for bid in recent_ids if bid in id_to_book]

    return render_template('index.html', popular=popular, recent_books=recent_books, **ctx)


# ---------------------------------------------------------------------------
# Routes: book CRUD
# ---------------------------------------------------------------------------

@app.route('/book/add', methods=['GET', 'POST'])
@admin_required
def book_add():
    genres = query_db('SELECT * FROM genres ORDER BY name')
    if request.method == 'POST':
        return _save_book(None, genres)
    return render_template('book_form.html', book=None, genres=genres, selected_genres=[])


@app.route('/book/<int:book_id>/edit', methods=['GET', 'POST'])
@editor_required
def book_edit(book_id):
    book = query_db('SELECT * FROM books WHERE id = %s', (book_id,), one=True)
    if not book:
        abort(404)
    genres = query_db('SELECT * FROM genres ORDER BY name')
    selected_genres = [
        r['genre_id'] for r in
        query_db('SELECT genre_id FROM book_genres WHERE book_id = %s', (book_id,))
    ]
    if request.method == 'POST':
        return _save_book(book_id, genres)
    return render_template('book_form.html', book=book, genres=genres, selected_genres=selected_genres)


def _save_book(book_id, genres):
    title = request.form.get('title', '').strip()
    description = sanitize(request.form.get('description', '').strip())
    year = request.form.get('year', '').strip()
    publisher = request.form.get('publisher', '').strip()
    author = request.form.get('author', '').strip()
    pages = request.form.get('pages', '').strip()
    genre_ids = request.form.getlist('genres')

    if not all([title, description, year, publisher, author, pages, genre_ids]):
        flash('При сохранении данных возникла ошибка. Проверьте корректность введённых данных.', 'danger')
        all_genres = query_db('SELECT * FROM genres ORDER BY name')
        book_data = {'title': title, 'description': description, 'year': year,
                     'publisher': publisher, 'author': author, 'pages': pages,
                     'id': book_id}
        return render_template('book_form.html', book=book_data, genres=all_genres,
                               selected_genres=[int(g) for g in genre_ids])

    db = get_db()
    try:
        with db.cursor() as cur:
            if book_id is None:
                cur.execute(
                    'INSERT INTO books (title, description, year, publisher, author, pages) '
                    'VALUES (%s, %s, %s, %s, %s, %s) RETURNING id',
                    (title, description, year, publisher, author, pages)
                )
                book_id = cur.fetchone()[0]
            else:
                cur.execute(
                    'UPDATE books SET title=%s, description=%s, year=%s, publisher=%s, author=%s, pages=%s '
                    'WHERE id=%s',
                    (title, description, year, publisher, author, pages, book_id)
                )

            cur.execute('DELETE FROM book_genres WHERE book_id = %s', (book_id,))
            for gid in genre_ids:
                cur.execute('INSERT INTO book_genres (book_id, genre_id) VALUES (%s, %s)', (book_id, gid))

        cover_file = request.files.get('cover')
        if cover_file and cover_file.filename:
            save_cover(cover_file, book_id)

        db.commit()
    except Exception as e:
        db.rollback()
        app.logger.error(f'Error saving book: {e}')
        flash('При сохранении данных возникла ошибка. Проверьте корректность введённых данных.', 'danger')
        all_genres = query_db('SELECT * FROM genres ORDER BY name')
        book_data = {'title': title, 'description': description, 'year': year,
                     'publisher': publisher, 'author': author, 'pages': pages,
                     'id': book_id}
        return render_template('book_form.html', book=book_data, genres=all_genres,
                               selected_genres=[int(g) for g in genre_ids])

    flash('Книга успешно сохранена', 'success')
    return redirect(url_for('book_view', book_id=book_id))


@app.route('/book/<int:book_id>/delete', methods=['POST'])
@admin_required
def book_delete(book_id):
    cover = query_db('SELECT filename FROM covers WHERE book_id = %s', (book_id,), one=True)
    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute('DELETE FROM books WHERE id = %s', (book_id,))
        db.commit()
    except Exception as e:
        db.rollback()
        app.logger.error(f'Error deleting book: {e}')
        flash('Ошибка при удалении книги', 'danger')
        return redirect(url_for('index'))

    if cover:
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], cover['filename'])
        if os.path.exists(filepath):
            os.remove(filepath)

    flash('Книга успешно удалена', 'success')
    return redirect(url_for('index'))


# ---------------------------------------------------------------------------
# Routes: book view
# ---------------------------------------------------------------------------

@app.route('/book/<int:book_id>')
def book_view(book_id):
    book = query_db(
        '''SELECT b.*,
            STRING_AGG(DISTINCT g.name, ', ' ORDER BY g.name) AS genres,
            ROUND(AVG(r.rating)::numeric, 1) AS avg_rating,
            COUNT(DISTINCT r.id) AS review_count,
            c.filename AS cover_filename
           FROM books b
           LEFT JOIN book_genres bg ON b.id = bg.book_id
           LEFT JOIN genres g ON bg.genre_id = g.id
           LEFT JOIN reviews r ON b.id = r.book_id
           LEFT JOIN covers c ON b.id = c.book_id
           WHERE b.id = %s
           GROUP BY b.id, c.filename''',
        (book_id,), one=True
    )
    if not book:
        abort(404)

    book = dict(book)
    book['description_html'] = md_to_html(book['description'])

    reviews = query_db(
        '''SELECT r.*,
            CONCAT(u.last_name, ' ', u.first_name,
                CASE WHEN u.middle_name IS NOT NULL AND u.middle_name != ''
                     THEN CONCAT(' ', u.middle_name) ELSE '' END
            ) AS user_full_name
           FROM reviews r
           JOIN users u ON r.user_id = u.id
           WHERE r.book_id = %s
           ORDER BY r.created_at DESC''',
        (book_id,)
    )

    reviews = [dict(r) for r in reviews]
    for rev in reviews:
        rev['text_html'] = md_to_html(rev['text'])

    user_review = None
    if current_user.is_authenticated:
        user_review = query_db(
            'SELECT * FROM reviews WHERE book_id = %s AND user_id = %s',
            (book_id, current_user.id), one=True
        )
        if user_review:
            user_review = dict(user_review)
            user_review['text_html'] = md_to_html(user_review['text'])

    record_visit(book_id)

    return render_template(
        'book_view.html',
        book=book,
        reviews=reviews,
        user_review=user_review,
    )


# ---------------------------------------------------------------------------
# Routes: reviews
# ---------------------------------------------------------------------------

RATING_LABELS = {
    5: 'отлично', 4: 'хорошо', 3: 'удовлетворительно',
    2: 'неудовлетворительно', 1: 'плохо', 0: 'ужасно'
}


@app.route('/book/<int:book_id>/review', methods=['GET', 'POST'])
@login_required
def review_add(book_id):
    book = query_db('SELECT * FROM books WHERE id = %s', (book_id,), one=True)
    if not book:
        abort(404)

    existing = query_db(
        'SELECT id FROM reviews WHERE book_id = %s AND user_id = %s',
        (book_id, current_user.id), one=True
    )
    if existing:
        flash('Вы уже оставляли рецензию на эту книгу', 'warning')
        return redirect(url_for('book_view', book_id=book_id))

    if request.method == 'POST':
        rating = request.form.get('rating', 5, type=int)
        text = sanitize(request.form.get('text', '').strip())
        if not text or rating not in RATING_LABELS:
            flash('При сохранении данных возникла ошибка. Проверьте корректность введённых данных.', 'danger')
            return render_template('review_form.html', book=book, rating_labels=RATING_LABELS,
                                   rating=rating, text=text)
        db = get_db()
        try:
            with db.cursor() as cur:
                cur.execute(
                    'INSERT INTO reviews (book_id, user_id, rating, text) VALUES (%s, %s, %s, %s)',
                    (book_id, current_user.id, rating, text)
                )
            db.commit()
        except Exception as e:
            db.rollback()
            app.logger.error(f'Error saving review: {e}')
            flash('При сохранении данных возникла ошибка. Проверьте корректность введённых данных.', 'danger')
            return render_template('review_form.html', book=book, rating_labels=RATING_LABELS,
                                   rating=rating, text=text)
        return redirect(url_for('book_view', book_id=book_id))

    return render_template('review_form.html', book=book, rating_labels=RATING_LABELS,
                           rating=5, text='')


# ---------------------------------------------------------------------------
# Routes: review moderation (moderator + admin)
# ---------------------------------------------------------------------------

@app.route('/book/<int:book_id>/review/<int:review_id>/delete', methods=['POST'])
@login_required
def review_delete(book_id, review_id):
    review = query_db('SELECT * FROM reviews WHERE id = %s AND book_id = %s', (review_id, book_id), one=True)
    if not review:
        abort(404)

    # Удалить может автор рецензии или модератор/администратор
    if review['user_id'] != current_user.id and not current_user.can_edit:
        flash('У вас недостаточно прав для выполнения данного действия', 'danger')
        return redirect(url_for('book_view', book_id=book_id))

    db = get_db()
    try:
        with db.cursor() as cur:
            cur.execute('DELETE FROM reviews WHERE id = %s', (review_id,))
        db.commit()
        flash('Рецензия удалена', 'success')
    except Exception as e:
        db.rollback()
        app.logger.error(f'Error deleting review: {e}')
        flash('Ошибка при удалении рецензии', 'danger')
    return redirect(url_for('book_view', book_id=book_id))


# ---------------------------------------------------------------------------
# Routes: statistics (admin, variant 4)
# ---------------------------------------------------------------------------

@app.route('/statistics')
@admin_required
def statistics():
    return redirect(url_for('statistics_log'))


@app.route('/statistics/log')
@admin_required
def statistics_log():
    page = request.args.get('page', 1, type=int)
    per_page = app.config['PER_PAGE']
    offset = (page - 1) * per_page

    total_row = query_db('SELECT COUNT(*) AS cnt FROM visit_history', one=True)
    total = total_row['cnt'] if total_row else 0
    total_pages = max(1, (total + per_page - 1) // per_page)

    rows = query_db(
        '''SELECT vh.visited_at, b.title AS book_title,
            CASE WHEN vh.user_id IS NULL THEN 'Неаутентифицированный пользователь'
                 ELSE CONCAT(u.last_name, ' ', u.first_name,
                     CASE WHEN u.middle_name IS NOT NULL AND u.middle_name != ''
                          THEN CONCAT(' ', u.middle_name) ELSE '' END)
            END AS user_name
           FROM visit_history vh
           JOIN books b ON vh.book_id = b.id
           LEFT JOIN users u ON vh.user_id = u.id
           ORDER BY vh.visited_at DESC
           LIMIT %s OFFSET %s''',
        (per_page, offset)
    )
    return render_template('statistics.html', tab='log', rows=rows,
                           page=page, total_pages=total_pages)


@app.route('/statistics/views')
@admin_required
def statistics_views():
    page = request.args.get('page', 1, type=int)
    per_page = app.config['PER_PAGE']
    offset = (page - 1) * per_page
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')

    conditions = ['vh.user_id IS NOT NULL']
    params = []
    if date_from:
        conditions.append('DATE(vh.visited_at) >= %s')
        params.append(date_from)
    if date_to:
        conditions.append('DATE(vh.visited_at) <= %s')
        params.append(date_to)

    where = 'WHERE ' + ' AND '.join(conditions)

    total_row = query_db(
        f'SELECT COUNT(DISTINCT vh.book_id) AS cnt FROM visit_history vh {where}',
        tuple(params), one=True
    )
    total = total_row['cnt'] if total_row else 0
    total_pages = max(1, (total + per_page - 1) // per_page)

    rows = query_db(
        f'''SELECT b.id, b.title, COUNT(vh.id) AS views
           FROM visit_history vh
           JOIN books b ON vh.book_id = b.id
           {where}
           GROUP BY b.id, b.title
           ORDER BY views DESC
           LIMIT %s OFFSET %s''',
        tuple(params) + (per_page, offset)
    )
    return render_template('statistics.html', tab='views', rows=rows,
                           page=page, total_pages=total_pages,
                           date_from=date_from, date_to=date_to)


# ---------------------------------------------------------------------------
# Routes: CSV export
# ---------------------------------------------------------------------------

@app.route('/statistics/log/export')
@admin_required
def export_log():
    rows = query_db(
        '''SELECT vh.visited_at, b.title AS book_title,
            CASE WHEN vh.user_id IS NULL THEN 'Неаутентифицированный пользователь'
                 ELSE CONCAT(u.last_name, ' ', u.first_name,
                     CASE WHEN u.middle_name IS NOT NULL AND u.middle_name != ''
                          THEN CONCAT(' ', u.middle_name) ELSE '' END)
            END AS user_name
           FROM visit_history vh
           JOIN books b ON vh.book_id = b.id
           LEFT JOIN users u ON vh.user_id = u.id
           ORDER BY vh.visited_at DESC'''
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['№', 'ФИО пользователя', 'Название книги', 'Дата и время просмотра'])
    for i, row in enumerate(rows, 1):
        writer.writerow([i, row['user_name'], row['book_title'],
                         row['visited_at'].strftime('%d.%m.%Y %H:%M:%S')])
    output.seek(0)
    today = date.today().strftime('%Y-%m-%d')
    return send_file(
        io.BytesIO(output.getvalue().encode('utf-8-sig')),
        mimetype='text/csv',
        as_attachment=True,
        download_name=f'journal_{today}.csv'
    )


@app.route('/statistics/views/export')
@admin_required
def export_views():
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    conditions = ['vh.user_id IS NOT NULL']
    params = []
    if date_from:
        conditions.append('DATE(vh.visited_at) >= %s')
        params.append(date_from)
    if date_to:
        conditions.append('DATE(vh.visited_at) <= %s')
        params.append(date_to)
    where = 'WHERE ' + ' AND '.join(conditions)

    rows = query_db(
        f'''SELECT b.title, COUNT(vh.id) AS views
           FROM visit_history vh
           JOIN books b ON vh.book_id = b.id
           {where}
           GROUP BY b.id, b.title
           ORDER BY views DESC''',
        tuple(params)
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['№', 'Название книги', 'Количество просмотров'])
    for i, row in enumerate(rows, 1):
        writer.writerow([i, row['title'], row['views']])
    output.seek(0)
    today = date.today().strftime('%Y-%m-%d')
    return send_file(
        io.BytesIO(output.getvalue().encode('utf-8-sig')),
        mimetype='text/csv',
        as_attachment=True,
        download_name=f'book_stats_{today}.csv'
    )


# ---------------------------------------------------------------------------

if __name__ == '__main__':
    app.run(debug=True)
