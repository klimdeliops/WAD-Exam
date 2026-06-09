"""Создаёт базу данных library и применяет schema.sql."""
import psycopg2
import psycopg2.extras
import os

HOST = 'localhost'
PORT = 5432
USER = 'postgres'
PASSWORD = 'password123'
DB = 'library'

# 1. Создаём базу, если её нет
conn = psycopg2.connect(host=HOST, port=PORT, user=USER, password=PASSWORD, dbname='postgres')
conn.autocommit = True
cur = conn.cursor()
cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB,))
if cur.fetchone():
    print(f"База '{DB}' уже существует.")
else:
    cur.execute(f'CREATE DATABASE {DB}')
    print(f"База '{DB}' создана.")
cur.close()
conn.close()

# 2. Применяем schema.sql
schema_path = os.path.join(os.path.dirname(__file__), 'schema.sql')
with open(schema_path, encoding='utf-8') as f:
    sql = f.read()

conn2 = psycopg2.connect(host=HOST, port=PORT, user=USER, password=PASSWORD, dbname=DB)
conn2.autocommit = True
cur2 = conn2.cursor()
try:
    cur2.execute(sql)
    print("Схема и данные успешно применены.")
except Exception as e:
    print(f"Ошибка при применении схемы: {e}")
finally:
    cur2.close()
    conn2.close()
