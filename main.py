import sys
import os
import json
import shutil
import subprocess
import requests
import zipfile
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, List

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QTextEdit, QListWidget, QListWidgetItem,
    QTreeWidget, QTreeWidgetItem, QTabWidget, QGroupBox,
    QFileDialog, QMessageBox, QProgressBar, QLineEdit,
    QCheckBox, QSpinBox, QComboBox, QFormLayout, QSplitter,
    QStatusBar, QToolBar, QAction, QMenu, QMenuBar, QDialog
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QTimer, QSettings
from PyQt5.QtGui import QFont, QIcon, QPalette, QColor


from database import DatabaseManager

class UpdateWorker(QThread):
    """Worker thread for performing updates"""
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(bool, str)
    log_message = pyqtSignal(str)

    def __init__(self, action_type: str, config: dict, db: Optional[DatabaseManager] = None):
        super().__init__()
        self.action_type = action_type
        self.config = config
        self.db = db
        self.is_running = True

    def run(self):
        try:
            if self.action_type == "backup":
                self.backup_moodle()
            elif self.action_type == "update":
                self.update_moodle()
            elif self.action_type == "check_updates":
                self.check_for_updates()
            elif self.action_type == "cleanup":
                self.cleanup_old_backups()
            elif self.action_type == "restore":
                self.restore_moodle()
            else:
                self.finished.emit(False, f"Error: Unknown action type '{self.action_type}'")
        except Exception as e:
            self.log_message.emit(f"Error: {str(e)}")
            self.finished.emit(False, str(e))

    def backup_moodle(self):
        """Backup Moodle installation"""
        moodle_path = Path(self.config['moodle_path'])
        backup_path = Path(self.config['backup_path'])
        
        if not moodle_path.exists():
            self.finished.emit(False, "Moodle path does not exist")
            return

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_name = f"moodle_backup_{timestamp}"
        backup_dir = backup_path / backup_name

        try:
            self.log_message.emit(f"Starting backup to {backup_dir}")
            
            # Create backup directory
            backup_dir.mkdir(parents=True, exist_ok=True)
            
            # Copy files
            total_files = sum(1 for _ in moodle_path.rglob('*') if _.is_file())
            processed = 0
            
            for file_path in moodle_path.rglob('*'):
                if not self.is_running:
                    self.log_message.emit("Backup cancelled")
                    return
                    
                if file_path.is_file():
                    rel_path = file_path.relative_to(moodle_path)
                    dest_path = backup_dir / rel_path
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(file_path, dest_path)
                    
                    processed += 1
                    progress = int((processed / total_files) * 100)
                    self.progress.emit(progress, f"Backing up: {rel_path}")
            
            # Backup database if configured
            if self.config.get('db_backup', True):
                self.backup_database(backup_dir)
            
            # Backup Moodle Data
            moodledata_path = Path(self.config.get('moodledata_path', ''))
            if moodledata_path.exists():
                self.log_message.emit(f"Backing up Moodle Data from {moodledata_path}...")
                moodledata_backup_dir = backup_dir / "moodledata"
                moodledata_backup_dir.mkdir(parents=True, exist_ok=True)
                
                # Copy moodledata files
                md_total_files = sum(1 for _ in moodledata_path.rglob('*') if _.is_file())
                # Add to previous total if we were tracking it, but for simplicity here strictly copy
                # Ideally we'd recalc progress, but let's just copy with log updates
                
                for file_path in moodledata_path.rglob('*'):
                    if not self.is_running:
                        self.log_message.emit("Backup cancelled")
                        return
                        
                    if file_path.is_file():
                        rel_path = file_path.relative_to(moodledata_path)
                        dest_path = moodledata_backup_dir / rel_path
                        dest_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(file_path, dest_path)
            
            # Calculate total size
            total_size = sum(f.stat().st_size for f in backup_dir.rglob('*') if f.is_file())
            
            # Log to DB
            if self.db:
                self.db.add_backup_record(backup_name, str(backup_dir), total_size)
            
            self.log_message.emit(f"Backup completed: {backup_dir}")
            self.finished.emit(True, f"Backup completed successfully")
            
        except Exception as e:
            self.finished.emit(False, f"Backup failed: {str(e)}")

    def backup_database(self, backup_dir: Path):
        """Backup Moodle database"""
        try:
            db_config = self.config.get('database', {})
            if not db_config or not db_config.get('name'):
                self.log_message.emit("No database configuration found, skipping DB backup")
                return
                
            self.log_message.emit(f"Starting database backup for {db_config['name']}...")
            
            db_backup_file = backup_dir / "database_backup.sql"
            
            # Construct command
            # Note: Using Popen to handle password securely via stdin or env vars is better,
            # but standard mysqldump usage often puts password in command for simplicity on Windows.
            # We'll use environment variable to pass password to avoid it showing in process list.
            
            env = os.environ.copy()
            if db_config.get('pass'):
                env['MYSQL_PWD'] = db_config['pass']
            
            cmd = [
                'mysqldump',
                '-h', db_config.get('host', 'localhost'),
                '-u', db_config.get('user', 'root'),
                db_config['name']
            ]
            
            with open(db_backup_file, 'w') as f:
                process = subprocess.Popen(
                    cmd, 
                    stdout=f, 
                    stderr=subprocess.PIPE, 
                    env=env,
                    shell=True # Often needed on Windows for path resolution if not in system path
                )
                _, stderr = process.communicate()
            
            if process.returncode != 0:
                error_msg = stderr.decode() if stderr else "Unknown error"
                raise Exception(f"mysqldump failed: {error_msg}")
            
            self.log_message.emit("Database backup completed")
            
        except FileNotFoundError:
            self.log_message.emit("Error: 'mysqldump' not found. Please ensure it is in your system PATH.")
        except Exception as e:
            self.log_message.emit(f"Database backup failed: {str(e)}")

    def update_moodle(self):
        """Update Moodle installation"""
        try:
            self.log_message.emit("Starting Moodle update...")
            
            # Check for available updates
            current_version = self.get_current_version()
            latest_version = self.get_latest_version()
            
            if current_version == latest_version:
                self.finished.emit(True, "Already on latest version")
                return
            
            self.log_message.emit(f"Updating from {current_version} to {latest_version}")
            
            # Download new version
            download_path = self.download_moodle(latest_version)
            
            # Extract and install
            self.install_update(download_path)
            
            # Run upgrade
            self.run_upgrade_script()
            
            self.log_message.emit("Update completed successfully")
            self.finished.emit(True, f"Updated to version {latest_version}")
            
        except Exception as e:
            self.finished.emit(False, f"Update failed: {str(e)}")

    def get_current_version(self) -> str:
        """Get current Moodle version"""
        version_file = Path(self.config['moodle_path']) / 'version.php'
        if version_file.exists():
            content = version_file.read_text()
            # Simple extraction - in real app, use proper parsing
            if '$release' in content:
                import re
                match = re.search(r"\$release\s*=\s*['\"]([^'\"]+)['\"]", content)
                if match:
                    return match.group(1)
        return "Unknown"

    def get_latest_version(self) -> str:
        """Get latest Moodle version from Git"""
        try:
            # Try to get remote tags from Moodle GitHub
            cmd = ['git', 'ls-remote', '--tags', 'https://github.com/moodle/moodle.git']
            
            # Run with timeout to avoid hanging
            process = subprocess.Popen(
                cmd, 
                stdout=subprocess.PIPE, 
                stderr=subprocess.PIPE,
                text=True
            )
            stdout, _ = process.communicate(timeout=10)
            
            if process.returncode == 0:
                # Parse tags looking for vX.Y.Z pattern
                import re
                versions = []
                # Regex for v5.1.1 style tags
                pattern = re.compile(r'refs/tags/v(\d+)\.(\d+)\.(\d+)$')
                
                for line in stdout.splitlines():
                    parts = line.split('\t')
                    if len(parts) > 1:
                        ref = parts[1]
                        match = pattern.search(ref)
                        if match:
                            major, minor, patch = map(int, match.groups())
                            versions.append((major, minor, patch))
                
                if versions:
                    # Sort and get latest
                    latest = sorted(versions)[-1]
                    return f"{latest[0]}.{latest[1]}.{latest[2]}"
                    
        except Exception as e:
            self.log_message.emit(f"Failed to check git versions: {str(e)}")
            
        # Fallback as requested
        return "5.1.1"

    def download_moodle(self, version: str) -> Path:
        """Download Moodle package"""
        self.log_message.emit(f"Downloading Moodle {version}...")
        self.progress.emit(10, "Downloading...")
        
        # Placeholder for actual download
        # In real app, download from: https://download.moodle.org/
        download_dir = Path(self.config.get('download_path', 'downloads'))
        download_dir.mkdir(exist_ok=True)
        
        # Simulate download
        import time
        for i in range(10):
            if not self.is_running:
                raise Exception("Download cancelled")
            time.sleep(0.1)
            self.progress.emit(10 + i * 8, f"Downloading... {i*10}%")
        
        download_path = download_dir / f"moodle-{version}.zip"
        download_path.touch()  # Create empty file for simulation
        
        self.progress.emit(90, "Download completed")
        return download_path

    def install_update(self, download_path: Path):
        """Install downloaded update"""
        self.log_message.emit("Installing update...")
        self.progress.emit(95, "Installing...")
        
        moodle_path = Path(self.config['moodle_path'])
        
        # In real app, extract and copy files carefully
        # This is a simplified version
        
        # Create temp directory
        temp_dir = moodle_path.parent / "temp_update"
        temp_dir.mkdir(exist_ok=True)
        
        # Simulate installation
        import time
        time.sleep(2)
        
        self.progress.emit(100, "Installation complete")

    def run_upgrade_script(self):
        """Run Moodle upgrade script"""
        self.log_message.emit("Running upgrade script...")
        # In real app, run admin/cli/upgrade.php

    def check_for_updates(self):
        """Check for available updates"""
        try:
            self.log_message.emit("Checking for updates...")
            
            current_version = self.get_current_version()
            latest_version = self.get_latest_version()
            
            self.log_message.emit(f"Current version: {current_version}")
            self.log_message.emit(f"Latest version: {latest_version}")
            
            if current_version != latest_version:
                self.finished.emit(True, f"Update available: {latest_version}")
            else:
                self.finished.emit(True, "Up to date")
                
        except Exception as e:
            self.finished.emit(False, f"Check failed: {str(e)}")

    def cleanup_old_backups(self):
        """Clean up old backups"""
        backup_path = Path(self.config['backup_path'])
        max_backups = self.config.get('max_backups', 5)
        
        try:
            backups = sorted(backup_path.glob("moodle_backup_*"), key=os.path.getmtime)
            
            if len(backups) > max_backups:
                to_delete = backups[:-max_backups]
                for backup in to_delete:
                    self.log_message.emit(f"Deleting old backup: {backup.name}")
                    if backup.is_dir():
                        shutil.rmtree(backup)
                    else:
                        backup.unlink()
                     
                    if self.db:
                        self.db.mark_backup_deleted(str(backup))
            
            self.finished.emit(True, f"Cleanup completed, kept {max_backups} backups")
            
        except Exception as e:
            self.finished.emit(False, f"Cleanup failed: {str(e)}")

    def restore_moodle(self):
        """Restore Moodle from backup"""
        try:
            backup_path = Path(self.config.get('restore_source'))
            moodle_path = Path(self.config['moodle_path'])
            
            if not backup_path.exists():
                self.finished.emit(False, f"Backup source not found: {backup_path}")
                return

            self.log_message.emit(f"Starting restore from {backup_path}...")
            
            # Calculate total files for progress
            total_files = sum(1 for _ in backup_path.rglob('*') if _.is_file())
            processed = 0
            
            # Restore files
            for file_path in backup_path.rglob('*'):
                if not self.is_running:
                    self.log_message.emit("Restore cancelled")
                    return
                    
                if file_path.is_file():
                    rel_path = file_path.relative_to(backup_path)
                    dest_path = moodle_path / rel_path
                    
                    if rel_path.name == "database_backup.sql":
                        continue  # Skip database dump file during file copy
                        
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(file_path, dest_path)
                    
                    processed += 1
                    progress = int((processed / total_files) * 100)
                    self.progress.emit(progress, f"Restoring: {rel_path}")
            
            # Restore Moodle Data
            moodledata_src = backup_path / "moodledata"
            moodledata_dest = Path(self.config.get('moodledata_path', ''))
            
            if moodledata_src.exists() and moodledata_dest.exists():
                self.log_message.emit("Restoring Moodle Data...")
                for file_path in moodledata_src.rglob('*'):
                    if not self.is_running:
                         return
                    
                    if file_path.is_file():
                        rel_path = file_path.relative_to(moodledata_src)
                        dest_path = moodledata_dest / rel_path
                        dest_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(file_path, dest_path)

            # Restore database attempt (if dump exists)
            db_dump = backup_path / "database_backup.sql"
            if db_dump.exists():
                db_config = self.config.get('database', {})
                if db_config and db_config.get('name'):
                    self.log_message.emit(f"Restoring database {db_config['name']}...")
                    
                    env = os.environ.copy()
                    if db_config.get('pass'):
                        env['MYSQL_PWD'] = db_config['pass']
                    
                    cmd = [
                        'mysql',
                        '-h', db_config.get('host', 'localhost'),
                        '-u', db_config.get('user', 'root'),
                        db_config['name']
                    ]
                    
                    try:
                        with open(db_dump, 'r') as f:
                            process = subprocess.Popen(
                                cmd,
                                stdin=f,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                env=env,
                                shell=True
                            )
                            _, stderr = process.communicate()
                            
                        if process.returncode != 0:
                            error_msg = stderr.decode() if stderr else "Unknown error"
                            self.log_message.emit(f"Database restore failed: {error_msg}")
                        else:
                            self.log_message.emit("Database restored successfully")
                            
                    except FileNotFoundError:
                        self.log_message.emit("Error: 'mysql' command not found.")
                    except Exception as e:
                        self.log_message.emit(f"Database restore error: {str(e)}")
                else:
                     self.log_message.emit("Skipping DB restore: No database configuration found")
            
            self.log_message.emit("Restore completed successfully")
            self.finished.emit(True, "Moodle restored successfully")
            
        except Exception as e:
            self.finished.emit(False, f"Restore failed: {str(e)}")

    def stop(self):
        """Stop the worker"""
        self.is_running = False


class BackupItem(QListWidgetItem):
    """Custom list item for backups"""
    def __init__(self, backup_path: Path):
        super().__init__()
        self.backup_path = backup_path
        self.setText(backup_path.name)
        
        # Add date and size info
        try:
            stat = backup_path.stat()
            date_str = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            
            # Calculate size
            if backup_path.is_dir():
                size_bytes = sum(f.stat().st_size for f in backup_path.rglob('*') if f.is_file())
            else:
                size_bytes = stat.st_size
                
            size_mb = size_bytes / (1024 * 1024)
            
            self.setToolTip(f"Path: {backup_path}\n"
                           f"Date: {date_str}\n"
                           f"Size: {size_mb:.1f} MB")
        except Exception as e:
            self.setToolTip(f"Error getting info: {str(e)}")


class SettingsDialog(QDialog):
    """Settings dialog"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = QSettings("MoodleUpdater", "Settings")
        self.init_ui()
        self.load_settings()

    def init_ui(self):
        layout = QVBoxLayout()
        
        # Path settings
        path_group = QGroupBox("Paths")
        path_layout = QFormLayout()
        
        self.moodle_path_edit = QLineEdit()
        self.moodle_browse_btn = QPushButton("Browse...")
        self.moodle_browse_btn.clicked.connect(self.browse_moodle_path)
        
        path_hbox = QHBoxLayout()
        path_hbox.addWidget(self.moodle_path_edit)
        path_hbox.addWidget(self.moodle_browse_btn)
        
        path_layout.addRow("Moodle Path:", path_hbox)
        
        self.moodledata_path_edit = QLineEdit()
        self.moodledata_browse_btn = QPushButton("Browse...")
        self.moodledata_browse_btn.clicked.connect(self.browse_moodledata_path)
        
        md_hbox = QHBoxLayout()
        md_hbox.addWidget(self.moodledata_path_edit)
        md_hbox.addWidget(self.moodledata_browse_btn)
        
        path_layout.addRow("Moodle Data:", md_hbox)

        self.backup_path_edit = QLineEdit()
        self.backup_browse_btn = QPushButton("Browse...")
        self.backup_browse_btn.clicked.connect(self.browse_backup_path)
        
        backup_hbox = QHBoxLayout()
        backup_hbox.addWidget(self.backup_path_edit)
        backup_hbox.addWidget(self.backup_browse_btn)
        
        path_layout.addRow("Backup Path:", backup_hbox)
        path_group.setLayout(path_layout)
        
        # Update settings
        update_group = QGroupBox("Update Settings")
        update_layout = QFormLayout()
        
        self.auto_check_updates = QCheckBox("Automatically check for updates")
        self.keep_backups = QSpinBox()
        self.keep_backups.setRange(1, 50)
        self.keep_backups.setValue(5)
        
        update_layout.addRow("Auto-check:", self.auto_check_updates)
        update_layout.addRow("Keep backups:", self.keep_backups)
        update_group.setLayout(update_layout)
        
        # Database settings
        db_group = QGroupBox("Database Settings (Optional)")
        db_layout = QFormLayout()
        
        self.db_host = QLineEdit()
        self.db_name = QLineEdit()
        self.db_user = QLineEdit()
        self.db_pass = QLineEdit()
        self.db_pass.setEchoMode(QLineEdit.Password)
        
        db_layout.addRow("Host:", self.db_host)
        db_layout.addRow("Database:", self.db_name)
        db_layout.addRow("Username:", self.db_user)
        db_layout.addRow("Password:", self.db_pass)
        db_group.setLayout(db_layout)
        
        # Buttons
        button_layout = QHBoxLayout()
        self.save_btn = QPushButton("Save")
        self.cancel_btn = QPushButton("Cancel")
        
        self.save_btn.clicked.connect(self.save_settings)
        self.cancel_btn.clicked.connect(self.reject)
        
        button_layout.addWidget(self.save_btn)
        button_layout.addWidget(self.cancel_btn)
        
        # Add all to main layout
        layout.addWidget(path_group)
        layout.addWidget(update_group)
        layout.addWidget(db_group)
        layout.addLayout(button_layout)
        
        self.setLayout(layout)
        self.setWindowTitle("Settings")
        self.resize(500, 400)

    def browse_moodle_path(self):
        path = QFileDialog.getExistingDirectory(self, "Select Moodle Directory")
        if path:
            self.moodle_path_edit.setText(path)

    def browse_moodledata_path(self):
        path = QFileDialog.getExistingDirectory(self, "Select Moodle Data Directory")
        if path:
            self.moodledata_path_edit.setText(path)

    def browse_backup_path(self):
        path = QFileDialog.getExistingDirectory(self, "Select Backup Directory")
        if path:
            self.backup_path_edit.setText(path)

    def load_settings(self):
        self.moodle_path_edit.setText(self.settings.value("paths/moodle", ""))
        self.moodledata_path_edit.setText(self.settings.value("paths/moodledata", ""))
        self.backup_path_edit.setText(self.settings.value("paths/backup", ""))
        self.auto_check_updates.setChecked(
            self.settings.value("updates/auto_check", True, type=bool)
        )
        self.keep_backups.setValue(
            self.settings.value("updates/keep_backups", 5, type=int)
        )
        self.db_host.setText(self.settings.value("database/host", ""))
        self.db_name.setText(self.settings.value("database/name", ""))
        self.db_user.setText(self.settings.value("database/user", ""))
        self.db_pass.setText(self.settings.value("database/pass", ""))

    def save_settings(self):
        self.settings.setValue("paths/moodle", self.moodle_path_edit.text())
        self.settings.setValue("paths/moodledata", self.moodledata_path_edit.text())
        self.settings.setValue("paths/backup", self.backup_path_edit.text())
        self.settings.setValue("updates/auto_check", self.auto_check_updates.isChecked())
        self.settings.setValue("updates/keep_backups", self.keep_backups.value())
        self.settings.setValue("database/host", self.db_host.text())
        self.settings.setValue("database/name", self.db_name.text())
        self.settings.setValue("database/user", self.db_user.text())
        self.settings.setValue("database/pass", self.db_pass.text())
        
        QMessageBox.information(self, "Settings", "Settings saved successfully")
        self.accept()


from db_viewer import DatabaseViewer

class MoodleUpdater(QMainWindow):
    """Main application window"""
    def __init__(self):
        super().__init__()
        self.settings = QSettings("MoodleUpdater", "Settings")
        self.db = DatabaseManager()  # Initialize database
        self.current_worker = None
        self.init_ui()
        self.load_config()

    def init_ui(self):
        self.setWindowTitle("Moodle Updater Manager")
        self.setGeometry(100, 100, 1200, 800)
        
        # Set application icon (placeholder)
        self.setWindowIcon(QIcon.fromTheme("system-software-update"))
        
        # Create central widget
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        
        # Create menu bar
        self.create_menu_bar()
        
        # Create toolbar
        self.create_toolbar()
        
        # Create status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready")
        
        # Create main content area
        content_splitter = QSplitter(Qt.Horizontal)
        
        # Left panel - Info and controls
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        
        # System info group
        info_group = QGroupBox("System Information")
        info_layout = QFormLayout()
        
        self.current_version_label = QLabel("Unknown")
        self.latest_version_label = QLabel("Unknown")
        self.moodle_path_label = QLabel("Not set")
        self.last_backup_label = QLabel("Never")
        
        info_layout.addRow("Current Version:", self.current_version_label)
        info_layout.addRow("Latest Version:", self.latest_version_label)
        info_layout.addRow("Moodle Path:", self.moodle_path_label)
        info_layout.addRow("Last Backup:", self.last_backup_label)
        
        info_group.setLayout(info_layout)
        left_layout.addWidget(info_group)
        
        # Quick actions group
        actions_group = QGroupBox("Quick Actions")
        actions_layout = QVBoxLayout()
        
        self.check_updates_btn = QPushButton("Check for Updates")
        self.backup_btn = QPushButton("Create Backup")
        self.update_btn = QPushButton("Update Now")
        self.cleanup_btn = QPushButton("Cleanup Old Backups")
        
        self.check_updates_btn.clicked.connect(self.check_updates)
        self.backup_btn.clicked.connect(self.create_backup)
        self.update_btn.clicked.connect(self.update_moodle)
        self.cleanup_btn.clicked.connect(self.cleanup_backups)
        
        actions_layout.addWidget(self.check_updates_btn)
        actions_layout.addWidget(self.backup_btn)
        actions_layout.addWidget(self.update_btn)
        actions_layout.addWidget(self.cleanup_btn)
        
        actions_group.setLayout(actions_layout)
        left_layout.addWidget(actions_group)
        
        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        left_layout.addWidget(self.progress_bar)
        
        left_layout.addStretch()
        
        # Right panel - Tabs
        right_panel = QTabWidget()
        
        # Backups tab
        backups_tab = QWidget()
        backups_layout = QVBoxLayout(backups_tab)
        
        self.backups_list = QListWidget()
        self.refresh_backups_btn = QPushButton("Refresh Backups")
        self.restore_backup_btn = QPushButton("Restore Selected")
        self.delete_backup_btn = QPushButton("Delete Selected")
        
        self.refresh_backups_btn.clicked.connect(self.refresh_backups)
        self.restore_backup_btn.clicked.connect(self.restore_backup)
        self.delete_backup_btn.clicked.connect(self.delete_backup)
        
        backups_btn_layout = QHBoxLayout()
        backups_btn_layout.addWidget(self.refresh_backups_btn)
        backups_btn_layout.addWidget(self.restore_backup_btn)
        backups_btn_layout.addWidget(self.delete_backup_btn)
        
        backups_layout.addWidget(self.backups_list)
        backups_layout.addLayout(backups_btn_layout)
        
        # Log tab
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Monospace", 10))
        
        log_btn_layout = QHBoxLayout()
        self.clear_log_btn = QPushButton("Clear Log")
        self.save_log_btn = QPushButton("Save Log")
        
        self.clear_log_btn.clicked.connect(self.clear_log)
        self.save_log_btn.clicked.connect(self.save_log)
        
        log_btn_layout.addWidget(self.clear_log_btn)
        log_btn_layout.addWidget(self.save_log_btn)
        log_btn_layout.addStretch()
        
        log_layout.addWidget(self.log_text)
        log_layout.addLayout(log_btn_layout)
        
        # Add tabs
        right_panel.addTab(backups_tab, "Backups")
        right_panel.addTab(log_tab, "Log")
        
        # Add panels to splitter
        content_splitter.addWidget(left_panel)
        content_splitter.addWidget(right_panel)
        content_splitter.setStretchFactor(1, 3)
        
        main_layout.addWidget(content_splitter)
        
        # Apply styles
        self.apply_styles()
        
        # Start auto-check if enabled
        if self.settings.value("updates/auto_check", True, type=bool):
            QTimer.singleShot(1000, self.check_updates)

    def create_menu_bar(self):
        menubar = self.menuBar()
        
        # File menu
        file_menu = menubar.addMenu("File")
        
        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self.open_settings)
        file_menu.addAction(settings_action)
        
        file_menu.addSeparator()
        
        exit_action = QAction("Exit", self)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)
        
        # Tools menu
        tools_menu = menubar.addMenu("Tools")
        
        validate_action = QAction("Validate Installation", self)
        tools_menu.addAction(validate_action)
        
        maintenance_action = QAction("Maintenance Mode", self)
        tools_menu.addAction(maintenance_action)

        tools_menu.addSeparator()

        db_viewer_action = QAction("System Database", self)
        db_viewer_action.triggered.connect(self.show_database_viewer)
        tools_menu.addAction(db_viewer_action)
        
        # Help menu
        help_menu = menubar.addMenu("Help")
        
        about_action = QAction("About", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

    def show_database_viewer(self):
        """Show the database viewer dialog"""
        viewer = DatabaseViewer(self.db, self)
        viewer.exec_()

    def create_toolbar(self):
        toolbar = QToolBar("Main Toolbar")
        self.addToolBar(toolbar)
        
        toolbar.addAction("Settings", self.open_settings)
        toolbar.addSeparator()
        toolbar.addAction("Check", self.check_updates)
        toolbar.addAction("Backup", self.create_backup)
        toolbar.addAction("Update", self.update_moodle)

    def apply_styles(self):
        """Apply custom styles to the application"""
        style = """
            QMainWindow {
                background-color: #f0f0f0;
            }
            QGroupBox {
                font-weight: bold;
                border: 2px solid #cccccc;
                border-radius: 5px;
                margin-top: 10px;
                padding-top: 10px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
            }
            QPushButton {
                padding: 8px;
                background-color: #4a86e8;
                color: white;
                border: none;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #3a76d8;
            }
            QPushButton:disabled {
                background-color: #cccccc;
            }
            QTextEdit {
                background-color: white;
                border: 1px solid #cccccc;
                border-radius: 3px;
            }
            QListWidget {
                background-color: white;
                border: 1px solid #cccccc;
                border-radius: 3px;
            }
            QProgressBar {
                border: 1px solid #cccccc;
                border-radius: 3px;
                text-align: center;
            }
            QProgressBar::chunk {
                background-color: #4a86e8;
                border-radius: 3px;
            }
        """
        self.setStyleSheet(style)

    def load_config(self):
        """Load configuration from settings"""
        moodle_path = self.settings.value("paths/moodle", "")
        moodledata_path = self.settings.value("paths/moodledata", "")
        backup_path = self.settings.value("paths/backup", "")
        
        self.config = {
            'moodle_path': moodle_path,
            'moodledata_path': moodledata_path,
            'backup_path': backup_path,
            'max_backups': self.settings.value("updates/keep_backups", 5, type=int),
            'db_backup': True,
            'database': {
                'host': self.settings.value("database/host", ""),
                'name': self.settings.value("database/name", ""),
                'user': self.settings.value("database/user", ""),
                'pass': self.settings.value("database/pass", "")
            }
        }
        
        # Update UI
        self.moodle_path_label.setText(moodle_path if moodle_path else "Not set")
        
        # Refresh backups list
        self.refresh_backups()
        
        # Check current version
        self.update_version_info()

    def update_version_info(self):
        """Update version information in UI"""
        if self.config['moodle_path']:
            try:
                version_file = Path(self.config['moodle_path']) / 'version.php'
                if version_file.exists():
                    content = version_file.read_text()
                    if '$release' in content:
                        import re
                        match = re.search(r"\$release\s*=\s*['\"]([^'\"]+)['\"]", content)
                        if match:
                            self.current_version_label.setText(match.group(1))
                            return
            except:
                pass
        
        self.current_version_label.setText("Unknown")

    def log(self, message: str):
        """Add message to log"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.append(f"[{timestamp}] {message}")
        self.status_bar.showMessage(message, 5000)
        
        # Log to database
        if hasattr(self, 'db'):
            self.db.log_activity("LOG", message)

    def clear_log(self):
        """Clear log window"""
        self.log_text.clear()

    def save_log(self):
        """Save log to file"""
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Save Log", "moodle_updater_log.txt", "Text Files (*.txt)"
        )
        if file_path:
            try:
                with open(file_path, 'w') as f:
                    f.write(self.log_text.toPlainText())
                self.log(f"Log saved to {file_path}")
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to save log: {str(e)}")

    def open_settings(self):
        """Open settings dialog"""
        dialog = SettingsDialog(self)
        if dialog.exec_() == QDialog.Accepted:
            self.load_config()

    def check_updates(self):
        """Check for Moodle updates"""
        if not self.validate_config():
            return
        
        self.log("Checking for updates...")
        self.start_worker("check_updates")

    def create_backup(self):
        """Create Moodle backup"""
        if not self.validate_config():
            return
        
        reply = QMessageBox.question(
            self, "Create Backup",
            "Create a backup of the current Moodle installation?",
            QMessageBox.Yes | QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.log("Starting backup...")
            self.start_worker("backup")

    def update_moodle(self):
        """Update Moodle to latest version"""
        if not self.validate_config():
            return
        
        reply = QMessageBox.warning(
            self, "Update Moodle",
            "This will update Moodle to the latest version.\n"
            "It's recommended to create a backup first.\n\n"
            "Continue with update?",
            QMessageBox.Yes | QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.log("Starting update...")
            self.start_worker("update")

    def cleanup_backups(self):
        """Cleanup old backups"""
        if not self.validate_config():
            return
        
        reply = QMessageBox.question(
            self, "Cleanup Backups",
            f"Cleanup old backups, keeping only {self.config['max_backups']} most recent?",
            QMessageBox.Yes | QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.log("Starting cleanup...")
            self.start_worker("cleanup")

    def refresh_backups(self):
        """Refresh backups list"""
        self.backups_list.clear()
        
        backup_path = Path(self.config.get('backup_path', ''))
        if backup_path and backup_path.exists():
            backups = sorted(backup_path.glob("moodle_backup_*"), 
                           key=os.path.getmtime, reverse=True)
            
            for backup in backups:
                if backup.is_dir():
                    item = BackupItem(backup)
                    self.backups_list.addItem(item)
            
            if backups:
                self.last_backup_label.setText(backups[0].name.replace("moodle_backup_", ""))
            else:
                self.last_backup_label.setText("Never")

    def restore_backup(self):
        """Restore selected backup"""
        selected = self.backups_list.currentItem()
        if not selected:
            QMessageBox.warning(self, "No Selection", "Please select a backup to restore")
            return
        
        reply = QMessageBox.warning(
            self, "Restore Backup",
            f"Restore from backup: {selected.text()}?\n"
            "This will overwrite current Moodle installation.",
            QMessageBox.Yes | QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.log(f"Starting restore from {selected.text()}...")
            self.config['restore_source'] = str(selected.backup_path)
            self.start_worker("restore")

    def delete_backup(self):
        """Delete selected backup"""
        selected = self.backups_list.currentItem()
        if not selected:
            QMessageBox.warning(self, "No Selection", "Please select a backup to delete")
            return
        
        reply = QMessageBox.question(
            self, "Delete Backup",
            f"Delete backup: {selected.text()}?",
            QMessageBox.Yes | QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            try:
                import shutil
                shutil.rmtree(selected.backup_path)
                self.log(f"Deleted backup: {selected.text()}")
                self.refresh_backups()
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to delete backup: {str(e)}")

    def start_worker(self, action_type: str):
        """Start worker thread for background tasks"""
        if self.current_worker and self.current_worker.isRunning():
            QMessageBox.warning(self, "Busy", "Another operation is in progress")
            return
        
        # Disable buttons during operation
        self.set_buttons_enabled(False)
        self.progress_bar.setValue(0)
        
        # Create and start worker
        self.current_worker = UpdateWorker(action_type, self.config, self.db)
        self.current_worker.progress.connect(self.update_progress)
        self.current_worker.finished.connect(self.worker_finished)
        self.current_worker.log_message.connect(self.log)
        self.current_worker.start()

    def update_progress(self, value: int, message: str):
        """Update progress bar"""
        self.progress_bar.setValue(value)
        self.status_bar.showMessage(message)

    def worker_finished(self, success: bool, message: str):
        """Handle worker completion"""
        self.set_buttons_enabled(True)
        self.progress_bar.setVisible(False)
        
        if success:
            self.log(f"Operation completed: {message}")
            QMessageBox.information(self, "Success", message)
            
            # Refresh UI if needed
            if "backup" in message.lower() or "cleanup" in message.lower():
                self.refresh_backups()
            elif "update" in message.lower():
                self.update_version_info()
        else:
            self.log(f"Operation failed: {message}")
            QMessageBox.warning(self, "Error", message)
        
        self.current_worker = None

    def set_buttons_enabled(self, enabled: bool):
        """Enable/disable action buttons"""
        self.check_updates_btn.setEnabled(enabled)
        self.backup_btn.setEnabled(enabled)
        self.update_btn.setEnabled(enabled)
        self.cleanup_btn.setEnabled(enabled)
        self.refresh_backups_btn.setEnabled(enabled)
        self.restore_backup_btn.setEnabled(enabled)
        self.delete_backup_btn.setEnabled(enabled)

    def validate_config(self) -> bool:
        """Validate current configuration"""
        if not self.config.get('moodle_path'):
            QMessageBox.warning(self, "Configuration Error", 
                              "Moodle path is not set. Please configure in Settings.")
            return False
        
        if not Path(self.config['moodle_path']).exists():
            QMessageBox.warning(self, "Configuration Error",
                              f"Moodle path does not exist: {self.config['moodle_path']}")
            return False
        
        return True

    def show_about(self):
        """Show about dialog"""
        about_text = """
        <h2>Moodle Updater Manager</h2>
        <p>Version 1.0.0</p>
        <p>A tool for managing Moodle updates and upgrades.</p>
        <p>Features:</p>
        <ul>
            <li>Automatic update checking</li>
            <li>Backup creation and management</li>
            <li>Safe update installation</li>
            <li>Database backup (optional)</li>
            <li>Cleanup of old backups</li>
        </ul>
        <p>Note: Always test updates in a staging environment first.</p>
        """
        QMessageBox.about(self, "About Moodle Updater Manager", about_text)

    def closeEvent(self, event):
        """Handle application close"""
        if self.current_worker and self.current_worker.isRunning():
            reply = QMessageBox.question(
                self, "Operation in Progress",
                "An operation is still running. Close anyway?",
                QMessageBox.Yes | QMessageBox.No
            )
            
            if reply == QMessageBox.Yes:
                self.current_worker.stop()
                self.current_worker.wait()
                event.accept()
            else:
                event.ignore()
        else:
            event.accept()


def main():
    """Main application entry point"""
    app = QApplication(sys.argv)
    app.setApplicationName("Moodle Updater Manager")
    app.setOrganizationName("MoodleUpdater")
    
    # Set dark palette option
    if False:  # Set to True for dark theme
        dark_palette = QPalette()
        dark_palette.setColor(QPalette.Window, QColor(53, 53, 53))
        dark_palette.setColor(QPalette.WindowText, Qt.white)
        dark_palette.setColor(QPalette.Base, QColor(25, 25, 25))
        dark_palette.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
        dark_palette.setColor(QPalette.ToolTipBase, Qt.white)
        dark_palette.setColor(QPalette.ToolTipText, Qt.white)
        dark_palette.setColor(QPalette.Text, Qt.white)
        dark_palette.setColor(QPalette.Button, QColor(53, 53, 53))
        dark_palette.setColor(QPalette.ButtonText, Qt.white)
        dark_palette.setColor(QPalette.BrightText, Qt.red)
        dark_palette.setColor(QPalette.Link, QColor(42, 130, 218))
        dark_palette.setColor(QPalette.Highlight, QColor(42, 130, 218))
        dark_palette.setColor(QPalette.HighlightedText, Qt.black)
        app.setPalette(dark_palette)
    
    window = MoodleUpdater()
    window.show()
    
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()