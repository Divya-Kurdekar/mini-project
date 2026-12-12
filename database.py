
import os
import sqlite3


# --------------------------------------------------
# DATABASE CONFIGURATION
# --------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DATABASE_PATH = os.path.join(BASE_DIR, "database.db")


# --------------------------------------------------
# REQUIRED TABLES
# --------------------------------------------------

REQUIRED_TABLES = {
    "users",
    "wards",
    "water_sources",
    "complaints",
    "complaint_updates",
    "water_tests",
    "notifications",
    "sms_logs",
    "government_water_tests",
    "government_test_parameters",
    "karnataka_districts",
    "karnataka_taluks",
    "karnataka_villages"
}


# --------------------------------------------------
# CONNECT TO SQLITE DATABASE
# --------------------------------------------------

def get_db_connection():

    if not os.path.exists(DATABASE_PATH):
        raise RuntimeError(
            "SQLite database not found: " + DATABASE_PATH
        )

    try:
        connection = sqlite3.connect(
            DATABASE_PATH,
            timeout=30
        )

        # Supports both row["column"] and row[0].
        connection.row_factory = sqlite3.Row

        return connection

    except sqlite3.Error as error:
        raise RuntimeError(
            "Could not connect to SQLite database: "
            + str(error)
        ) from error


# --------------------------------------------------
# DATABASE INITIALIZATION
# Verify existing tables without deleting records.
# --------------------------------------------------

def initialize_database():

    connection = get_db_connection()

    try:
        cursor = connection.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
        """)

        existing_tables = {
            row["name"]
            for row in cursor.fetchall()
        }

        missing_tables = REQUIRED_TABLES - existing_tables

        if missing_tables:
            raise RuntimeError(
                "Some required SQLite tables are missing: "
                + ", ".join(sorted(missing_tables))
            )

        print("SQLite database connected successfully.")
        print("All 13 application tables are available.")
        print("Database location:", DATABASE_PATH)

    finally:
        connection.close()
