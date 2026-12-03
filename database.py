"""EN: Database connection shared by app.py and permissions.py.
    It lives in its own module so both can import it without a circular import.
    Two backends: PostgreSQL when DATABASE_URL is set (production, e.g. Neon on Vercel),
    otherwise the local SQLite file project.db (development and the default tests).
PT: Conexão com o banco compartilhada pelo app.py e pelo permissions.py.
    Fica num módulo próprio para os dois importarem sem criar import circular.
    Dois bancos: PostgreSQL quando DATABASE_URL existe (produção, ex.: Neon na Vercel),
    senão o arquivo SQLite local project.db (desenvolvimento e os testes padrão).
"""

import atexit
import os
import re
import sqlite3

from cs50 import SQL

# EN: CS50's SQL loads SQLAlchemy only on the first query, and SQLAlchemy asks the operating
#     system for the machine type when it loads. On Windows that question (WMI) can take
#     tens of seconds inside a web server thread, which froze the first login after the
#     server started. Importing it here runs that question once, at startup, in the main thread.
# PT: O SQL do CS50 só carrega o SQLAlchemy na primeira consulta, e o SQLAlchemy pergunta ao
#     sistema operacional o tipo da máquina ao carregar. No Windows essa pergunta (WMI) pode
#     levar dezenas de segundos dentro de uma thread do servidor web, o que travava o primeiro
#     login depois de subir o servidor. Importar aqui faz essa pergunta uma vez, ao iniciar,
#     na linha principal.
import sqlalchemy  # noqa: F401,E402

# EN: The database file lives next to this file, whatever folder flask is started from
# PT: O arquivo do banco fica ao lado deste arquivo, de qualquer pasta que o flask seja iniciado
ROOT = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(ROOT, "project.db")
SCHEMA = os.path.join(ROOT, "schema.sql")

# EN: PostgreSQL URL (Neon/Vercel give "postgres://..."; SQLAlchemy wants "postgresql://...")
# PT: URL do PostgreSQL (Neon/Vercel dão "postgres://..."; o SQLAlchemy quer "postgresql://...")
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or None

# EN: Opened lazily, so 'flask init-db' can run before the file exists
# PT: Aberto só no primeiro uso, para o 'flask init-db' rodar antes do arquivo existir
_db = None


def _postgres_url(url):
    return "postgresql://" + url.split("://", 1)[1]


def _sqlalchemy_url(url):
    # EN: psycopg2 driver, named explicitly | PT: driver psycopg2, com o nome explícito
    return "postgresql+psycopg2://" + url.split("://", 1)[1]


def is_postgres():
    """EN: True when the app talks to PostgreSQL. | PT: True quando o app usa PostgreSQL."""
    return DATABASE_URL is not None


def get_db():
    """EN: Return the cs50 SQL connection, opening it on first use.
    PT: Devolve a conexão SQL do cs50, abrindo-a no primeiro uso.
    """
    global _db
    if _db is None:
        if is_postgres():
            _db = SQL(_sqlalchemy_url(DATABASE_URL))
        else:
            if not os.path.exists(DATABASE):
                raise RuntimeError("project.db not found. Run 'flask init-db' first.")
            _db = SQL("sqlite:///" + DATABASE.replace(os.sep, "/"))
    return _db


@atexit.register
def _close_at_exit():
    """EN: Close the connection while Python is still running. Without this, CS50's library
        closes it during interpreter shutdown, when SQLAlchemy is already half gone, and
        prints a harmless but alarming "Traceback" at the end of every command.
    PT: Fecha a conexão enquanto o Python ainda está rodando. Sem isso, a biblioteca do CS50
        fecha durante o encerramento do interpretador, quando o SQLAlchemy já está pela
        metade, e mostra um "Traceback" inofensivo, mas assustador, no fim de todo comando.
    """
    if _db is not None:
        _db._disconnect()


def use_database(path):
    """EN: Point the app to another SQLite file (used by tests).
    PT: Aponta o app para outro arquivo SQLite (usado nos testes).
    """
    global DATABASE, DATABASE_URL, _db
    DATABASE = path
    DATABASE_URL = None
    _db = None


def use_postgres(url):
    """EN: Point the app to another PostgreSQL database (used by tests).
    PT: Aponta o app para outro banco PostgreSQL (usado nos testes).
    """
    global DATABASE_URL, _db
    DATABASE_URL = url
    _db = None


# ---------------------------------------------------------------------------
# EN: SQL that differs between SQLite and PostgreSQL
# PT: SQL que muda entre SQLite e PostgreSQL
# ---------------------------------------------------------------------------

def like(column):
    """EN: Case-insensitive "contains" test for a search box. Use with escape_like().
    PT: Teste de "contém" sem diferenciar maiúsculas, para buscas. Use com escape_like().
    """
    return f"{column} {'ILIKE' if is_postgres() else 'LIKE'} ? ESCAPE '!'"


def group_concat(expression, separator):
    """EN: Join the values of a group into one text. | PT: Junta os valores de um grupo num texto."""
    function = "string_agg" if is_postgres() else "group_concat"
    return f"{function}({expression}, '{separator}')"


def postgres_schema(sql):
    """EN: Translate schema.sql (written for SQLite) to PostgreSQL. Only three things differ:
        the automatic id, the default creation date and SQLite-only words.
    PT: Traduz o schema.sql (escrito para SQLite) para PostgreSQL. Só três coisas mudam:
        o id automático, a data padrão de criação e palavras que só o SQLite conhece.
    """
    sql = sql.replace("INTEGER PRIMARY KEY", "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
    sql = sql.replace("DEFAULT CURRENT_TIMESTAMP",
                      "DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))")
    sql = re.sub(r"(?im)^\s*PRAGMA[^;]*;", "", sql)
    # EN: users points to workspaces, created right after it. SQLite accepts that; PostgreSQL
    #     needs the table first, so this one foreign key is added at the end.
    # PT: users aponta para workspaces, criada logo depois. O SQLite aceita; o PostgreSQL
    #     precisa da tabela antes, então essa chave estrangeira entra no fim.
    forward = "referred_by_workspace_id INTEGER REFERENCES workspaces (id) ON DELETE SET NULL"
    assert forward in re.sub(r" +", " ", sql), "schema.sql changed: update postgres_schema()"
    sql = re.sub(r"(referred_by_workspace_id\s+INTEGER)\s+REFERENCES workspaces \(id\) ON DELETE SET NULL", r"\1", sql)
    sql += ("\nALTER TABLE users ADD FOREIGN KEY (referred_by_workspace_id)"
            " REFERENCES workspaces (id) ON DELETE SET NULL DEFERRABLE INITIALLY IMMEDIATE;\n")
    return sql


def create_schema(reset=False):
    """EN: Build every table from schema.sql on the active database.
        reset=True deletes everything first (all data is lost).
    PT: Cria todas as tabelas do schema.sql no banco ativo.
        reset=True apaga tudo antes (todos os dados são perdidos).
    """
    global _db
    with open(SCHEMA, encoding="utf-8") as f:
        schema = f.read()

    if is_postgres():
        import psycopg2

        if _db is not None:
            _db._disconnect()
            _db = None
        connection = psycopg2.connect(_postgres_url(DATABASE_URL))
        try:
            with connection, connection.cursor() as cursor:
                cursor.execute("SELECT to_regclass('public.users') IS NOT NULL")
                exists = cursor.fetchone()[0]
                if exists and not reset:
                    raise FileExistsError("The database already has tables.")
                if exists:
                    cursor.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
                cursor.execute(postgres_schema(schema))
        finally:
            connection.close()
        return

    if os.path.exists(DATABASE):
        if not reset:
            raise FileExistsError("project.db already exists.")
        if _db is not None:
            _db._disconnect()
            _db = None
        os.remove(DATABASE)
    # EN: sqlite3 runs the whole script at once; the cs50 library runs one statement per call
    # PT: o sqlite3 roda o script inteiro de uma vez; a biblioteca cs50 roda um comando por chamada
    connection = sqlite3.connect(DATABASE)
    connection.executescript(schema)
    connection.close()


def binary(expression):
    """EN: Compare text byte by byte, like SQLite does ("P" before "p"), whatever the
        PostgreSQL server's language settings are.
    PT: Compara texto byte a byte, como o SQLite ("P" antes de "p"), qualquer que seja a
        configuração de idioma do servidor PostgreSQL.
    """
    return f'{expression} COLLATE "C"' if is_postgres() else expression


def copy_sqlite_to_postgres(sqlite_path):
    """EN: Replace every row of the PostgreSQL database with the rows of a SQLite file built
        from the same schema.sql, in a few bulk statements (one transaction). Used by the
        daily demo rebuild: seeding over the network row by row is too slow for Vercel.
    PT: Troca todas as linhas do banco PostgreSQL pelas linhas de um arquivo SQLite criado
        com o mesmo schema.sql, em poucos comandos em lote (uma transação). Usado na recriação
        diária da demo: semear pela rede linha a linha é lento demais para a Vercel.
    """
    import psycopg2
    from psycopg2.extras import execute_values

    with open(SCHEMA, encoding="utf-8") as f:
        tables = re.findall(r"(?im)^CREATE TABLE (\w+)", f.read())

    source = sqlite3.connect(sqlite_path)
    target = psycopg2.connect(_postgres_url(DATABASE_URL))
    try:
        with target, target.cursor() as cursor:
            # EN: users <-> workspaces point to each other; check that key at commit
            # PT: users <-> workspaces apontam um para o outro; essa chave é conferida no commit
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")
            cursor.execute("TRUNCATE " + ", ".join(tables) + " RESTART IDENTITY CASCADE")
            for table in tables:
                rows = source.execute(f"SELECT * FROM {table}")
                columns = [c[0] for c in rows.description]
                data = rows.fetchall()
                if data:
                    execute_values(cursor, f"INSERT INTO {table} ({', '.join(columns)}) VALUES %s", data,
                                   page_size=1000)
                if "id" in columns:
                    # EN: next automatic id after the copied ones | PT: próximo id automático depois dos copiados
                    cursor.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                                   f"COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false)")
    finally:
        source.close()
        target.close()
