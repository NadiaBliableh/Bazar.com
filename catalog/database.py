
import os
import sqlite3

DATABASE_PATH = os.environ.get(
    "DATABASE_PATH",
    os.path.join(os.path.dirname(__file__), "catalog.db")
)


def get_connection():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                subject TEXT NOT NULL,
                price REAL NOT NULL,
                quantity INTEGER NOT NULL
            )
        """)

        # Initial catalog: four original books and three new books.
        books = [
            (
                1,
                "How to get a good grade in DOS in 40 minutes a day",
                "Distributed Systems",
                10.0,
                10
            ),
            (
                2,
                "RPCs for Noobs",
                "Distributed Systems",
                12.0,
                10
            ),
            (
                3,
                "Xen and the Art of Surviving Undergraduate School",
                "Undergraduate School",
                15.0,
                10
            ),
            (
                4,
                "Cooking for the Impatient Undergrad",
                "Undergraduate School",
                8.0,
                10
            ),
            (
                5,
                "How to finish Project 3 on time",
                "Distributed Systems",
                14.0,
                10
            ),
            (
                6,
                "Why theory classes are so hard.",
                "Undergraduate School",
                11.0,
                10
            ),
            (
                7,
                "Spring in the Pioneer Valley",
                "Undergraduate School",
                9.0,
                10
            )
        ]

        # Insert missing books without overwriting existing records.
        connection.executemany("""
            INSERT OR IGNORE INTO books
            (id, title, subject, price, quantity)
            VALUES (?, ?, ?, ?, ?)
        """, books)
