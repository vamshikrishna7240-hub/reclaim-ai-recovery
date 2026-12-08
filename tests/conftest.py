"""Test configuration and fixtures."""
import pytest
import sqlite3
import os
import tempfile
import sys


# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(scope="module", autouse=True)
def isolated_db():
    """Use an isolated test database for each test session."""
    # Save original db path
    original_db = "lost_found.db"

    # Create a temporary database for testing
    test_db_fd, test_db_path = tempfile.mkstemp(suffix=".db")

    # Close the fd, sqlite will handle the file
    os.close(test_db_fd)

    # Backup original if exists
    backup_path = None
    if os.path.exists(original_db):
        backup_path = original_db + ".test_backup"
        os.rename(original_db, backup_path)

    # Patch the database path
    from db import database
    original_get_connection = database.get_connection

    def test_get_connection():
        conn = sqlite3.connect(test_db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    database.get_connection = test_get_connection

    # Initialize the database
    database.init_db()

    yield test_db_path

    # Cleanup - restore original database
    database.get_connection = original_get_connection

    # Remove test database
    if os.path.exists(test_db_path):
        os.remove(test_db_path)

    # Restore original database if it existed
    if backup_path and os.path.exists(backup_path):
        if os.path.exists(original_db):
            os.remove(original_db)
        os.rename(backup_path, original_db)
