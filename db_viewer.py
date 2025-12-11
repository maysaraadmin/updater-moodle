from PyQt5.QtWidgets import QDialog, QVBoxLayout, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView

class DatabaseViewer(QDialog):
    """Dialog to view internal system database contents"""
    def __init__(self, db_manager, parent=None):
        super().__init__(parent)
        self.db = db_manager
        self.init_ui()
        self.load_data()

    def init_ui(self):
        self.setWindowTitle("System Database Viewer")
        self.resize(800, 600)
        
        layout = QVBoxLayout()
        self.tabs = QTabWidget()
        
        # Activity Log Tab
        self.log_table = QTableWidget()
        self.log_table.setColumnCount(4)
        self.log_table.setHorizontalHeaderLabels(["ID", "Action", "Status", "Timestamp"])
        self.log_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.log_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tabs.addTab(self.log_table, "Activity Log")
        
        # Backups History Tab
        self.backup_table = QTableWidget()
        self.backup_table.setColumnCount(6)
        self.backup_table.setHorizontalHeaderLabels(["ID", "Filename", "Path", "Size (bytes)", "Created", "Deleted"])
        self.backup_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.backup_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tabs.addTab(self.backup_table, "Backup History")
        
        layout.addWidget(self.tabs)
        self.setLayout(layout)

    def load_data(self):
        # Load Activity Log (limit 100 for performance)
        activities = self.db.get_recent_activities(100)
        self.log_table.setRowCount(len(activities))
        for i, row in enumerate(activities):
            self.log_table.setItem(i, 0, QTableWidgetItem(str(row['id'])))
            self.log_table.setItem(i, 1, QTableWidgetItem(row['action_type'] + ": " + (row['message'] or "")))
            self.log_table.setItem(i, 2, QTableWidgetItem(row['status']))
            self.log_table.setItem(i, 3, QTableWidgetItem(row['timestamp']))
            
        # Load Backups (no limit)
        # We need a direct query method for all backups or use the existing active_backups one
        # Let's add a method to get ALL backups including deleted ones for history
        conn = self.db.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM backups ORDER BY created_at DESC")
        backups = [dict(row) for row in cursor.fetchall()]
        conn.close()
        
        self.backup_table.setRowCount(len(backups))
        for i, row in enumerate(backups):
            self.backup_table.setItem(i, 0, QTableWidgetItem(str(row['id'])))
            self.backup_table.setItem(i, 1, QTableWidgetItem(row['filename']))
            self.backup_table.setItem(i, 2, QTableWidgetItem(row['path']))
            self.backup_table.setItem(i, 3, QTableWidgetItem(str(row['size_bytes'])))
            self.backup_table.setItem(i, 4, QTableWidgetItem(row['created_at']))
            self.backup_table.setItem(i, 5, QTableWidgetItem("Yes" if row['is_deleted'] else "No"))
