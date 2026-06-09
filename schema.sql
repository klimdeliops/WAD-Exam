-- Электронная библиотека — схема PostgreSQL

CREATE TABLE IF NOT EXISTS roles (
    id   SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    login         VARCHAR(100) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    last_name     VARCHAR(100) NOT NULL,
    first_name    VARCHAR(100) NOT NULL,
    middle_name   VARCHAR(100),
    role_id       INT NOT NULL REFERENCES roles(id)
);

CREATE TABLE IF NOT EXISTS genres (
    id   SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS books (
    id          SERIAL PRIMARY KEY,
    title       VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    year        SMALLINT NOT NULL,
    publisher   VARCHAR(255) NOT NULL,
    author      VARCHAR(255) NOT NULL,
    pages       INT NOT NULL
);

CREATE TABLE IF NOT EXISTS book_genres (
    book_id  INT NOT NULL REFERENCES books(id)  ON DELETE CASCADE,
    genre_id INT NOT NULL REFERENCES genres(id) ON DELETE CASCADE,
    PRIMARY KEY (book_id, genre_id)
);

CREATE TABLE IF NOT EXISTS covers (
    id        SERIAL PRIMARY KEY,
    filename  VARCHAR(255) NOT NULL,
    mime_type VARCHAR(100) NOT NULL,
    md5_hash  VARCHAR(32)  NOT NULL,
    book_id   INT NOT NULL REFERENCES books(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS reviews (
    id         SERIAL PRIMARY KEY,
    book_id    INT NOT NULL REFERENCES books(id)  ON DELETE CASCADE,
    user_id    INT NOT NULL REFERENCES users(id)  ON DELETE CASCADE,
    rating     INT NOT NULL,
    text       TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- История просмотров (вариант 4)
CREATE TABLE IF NOT EXISTS visit_history (
    id         SERIAL PRIMARY KEY,
    book_id    INT NOT NULL REFERENCES books(id)  ON DELETE CASCADE,
    user_id    INT          REFERENCES users(id)  ON DELETE SET NULL,
    visited_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ── Начальные данные ────────────────────────────────────────────────────────

INSERT INTO roles (name, description) VALUES
('Администратор', 'Суперпользователь с полным доступом к системе, включая создание и удаление книг'),
('Модератор',     'Может редактировать данные книг и проводить модерацию рецензий'),
('Пользователь',  'Может оставлять рецензии на книги');

INSERT INTO genres (name) VALUES
('Роман'), ('Фантастика'), ('Детектив'), ('Приключения'),
('Научная литература'), ('Классика'), ('Исторический роман'),
('Ужасы'), ('Биография'), ('Поэзия');

-- Тестовые пользователи (пароль у всех: admin)
INSERT INTO users (login, password_hash, last_name, first_name, middle_name, role_id) VALUES
('admin', 'pbkdf2:sha256:600000$LHnFfkKBkLoVxDXM$03551181c2e4ab2fd2c240e09db0aaf7dd4cb36d582576deaf70d057b9671151', 'Администратов', 'Администратор', 'Иванович',  1),
('moder', 'pbkdf2:sha256:600000$LHnFfkKBkLoVxDXM$03551181c2e4ab2fd2c240e09db0aaf7dd4cb36d582576deaf70d057b9671151', 'Модераторов',   'Модератор',     'Петрович',  2),
('user1', 'pbkdf2:sha256:600000$LHnFfkKBkLoVxDXM$03551181c2e4ab2fd2c240e09db0aaf7dd4cb36d582576deaf70d057b9671151', 'Пользователев', 'Пользователь',  NULL,        3);
