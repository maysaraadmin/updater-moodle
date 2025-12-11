import sqlite3
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional

class DatabaseManager:
    """Manages the local SQLite database for the Moodle Updater application."""
    
    def __init__(self, db_path: str = "moodle_updater.db"):
        self.db_path = db_path
        self.init_database()

    def get_connection(self):
        """Create a database connection"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_database(self):
        """Initialize database tables"""
        conn = self.get_connection()
        cursor = conn.cursor()
        
        # Activity Log table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_type TEXT NOT NULL,
                message TEXT,
                status TEXT NOT NULL,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Backups metadata table (to track backups even if moved/to verify integrity)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS backups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                path TEXT NOT NULL,
                size_bytes INTEGER,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                is_deleted BOOLEAN DEFAULT 0
            )
        """)
        
        conn.commit()
        conn.close()

    def log_activity(self, action_type: str, message: str, status: str = "INFO"):
        """Log an activity to the database"""
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO activity_log (action_type, message, status, timestamp) VALUES (?, ?, ?, ?)",
                (action_type, message, status, datetime.now())
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Failed to log activity: {e}")

    def add_backup_record(self, filename: str, path: str, size_bytes: int):
        """Record a new backup"""
        try:
            conn = self.get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO backups (filename, path, size_bytes, created_at) VALUES (?, ?, ?, ?)",
                (filename, str(path), size_bytes, datetime.now())
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Failed to record backup: {e}")

    def get_recent_activities(self, limit: int = 50) -> List[dict]:
        """Get recent activities"""
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM activity_log ORDER BY timestamp DESC LIMIT ?",
            (limit,)
        )
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    def get_active_backups(self) -> List[dict]:
        """Get list of active backups"""
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM backups WHERE is_deleted = 0 ORDER BY created_at DESC"
        )
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    def mark_backup_deleted(self, path: str):
        """Mark a backup as deleted"""
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE backups SET is_deleted = 1 WHERE path = ?",
            (str(path),)
        )
        conn.commit()
        conn.close()
