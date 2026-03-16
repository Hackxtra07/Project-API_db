# main.py
import sys
import json
import sqlite3
from datetime import datetime
from typing import List, Dict, Any
import requests
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, 
    QListWidget, QListWidgetItem, QLineEdit, QTextEdit, 
    QComboBox, QFormLayout, QPushButton, QGroupBox, QLabel, 
    QMessageBox, QStatusBar
)
from PyQt6.QtCore import Qt
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError

# Register sqlite3 adapters for Python 3.12+ compatibility
def adapt_datetime(ts):
    return ts.isoformat()
def convert_datetime(s):
    return datetime.fromisoformat(s.decode())

sqlite3.register_adapter(datetime, adapt_datetime)
sqlite3.register_converter("TIMESTAMP", convert_datetime)

class DatabaseManager:
    def __init__(self, db_path="api_storage.db"):
        self.db_path = db_path
        self.mongo_uri = "mongodb+srv://manankamboj66_db_user:HeZJf1a7BKEQq3IF@globaldb.jmzxyvp.mongodb.net/?appName=GlobalDB"
        self.mongo_client = None
        self.mongo_db = None
        self.is_online = False
        
        self.init_database()
        self.check_connection()
    
    def check_connection(self):
        """Check if MongoDB is accessible"""
        try:
            self.mongo_client = MongoClient(self.mongo_uri, serverSelectionTimeoutMS=2000)
            self.mongo_client.admin.command('ping')
            self.mongo_db = self.mongo_client['API_Tester_DB']
            self.is_online = True
            print("Connected to MongoDB Atlas")
            self.sync_databases()
        except Exception as e:
            self.is_online = False
            self.mongo_client = None
            self.mongo_db = None
            print(f"Working Offline: {str(e)}")

    def init_database(self):
        """Initialize local SQLite database"""
        conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES)
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS apis (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                body TEXT,
                category TEXT,
                description TEXT,
                created_at TIMESTAMP,
                updated_at TIMESTAMP,
                is_active BOOLEAN DEFAULT 1,
                is_synced BOOLEAN DEFAULT 0
            )
        ''')
        conn.commit()
        conn.close()

    def sync_databases(self):
        """Two-way sync between Local and Cloud"""
        if not self.is_online or self.mongo_db is None:
            return

        conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        try:
            # 1. Local to Cloud (Push unsynced local changes)
            cursor.execute('SELECT * FROM apis WHERE is_synced = 0')
            unsynced = cursor.fetchall()
            for row in unsynced:
                data = dict(row)
                api_id = data.pop('id')
                data.pop('is_synced')
                if self.mongo_db is not None:
                    self.mongo_db.apis.update_one( # type: ignore
                        {'name': data['name']},
                        {'$set': data},
                        upsert=True
                    )
                cursor.execute('UPDATE apis SET is_synced = 1 WHERE id = ?', (api_id,))
            
            # 2. Cloud to Local (Pull missing active items from cloud)
            if self.mongo_db is not None:
                cloud_data = list(self.mongo_db.apis.find({'is_active': {'$ne': 0}})) # type: ignore
                for item in cloud_data:
                    # Check if this item exists local by name
                    cursor.execute('SELECT id FROM apis WHERE name = ?', (item['name'],))
                    if not cursor.fetchone():
                        # Use legacy columns with defaults for backward compatibility
                        cursor.execute('''
                            INSERT INTO apis (name, endpoint, method, body, category, description, created_at, updated_at, is_synced)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                        ''', (
                            item['name'], 
                            item.get('endpoint', '-'), 
                            item.get('method', 'KEY'),
                            item.get('body', ''), 
                            item.get('category', 'General'), 
                            item.get('description', ''), 
                            item.get('created_at', datetime.now()), 
                            item.get('updated_at', datetime.now())
                        ))
            
            conn.commit()
            print("Two-way sync successful")
        except Exception as e:
            print(f"Sync failed: {e}")
        finally:
            conn.close()

    def add_api(self, data: Dict):
        """Add new key entry"""
        now = datetime.now()
        conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO apis (name, endpoint, method, body, category, description, created_at, updated_at, is_synced)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            data['name'], '-', 'KEY', data['body'], data.get('category', 'General'),
            data.get('description', ''), now, now,
            1 if self.is_online else 0
        ))
        conn.commit()
        conn.close()

        if self.is_online and self.mongo_db is not None:
            try:
                data['created_at'] = now
                data['updated_at'] = now
                self.mongo_db.apis.update_one({'name': data['name']}, {'$set': data}, upsert=True)
            except: pass

    def update_api(self, api_id: int, data: Dict):
        """Update existing entry"""
        now = datetime.now()
        conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES)
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE apis SET name=?, endpoint=?, method=?, body=?, category=?, description=?, updated_at=?, is_synced=?
            WHERE id=?
        ''', (
            data['name'], '-', 'KEY', data['body'], data.get('category', 'General'),
            data.get('description', ''), now, 1 if self.is_online else 0, api_id
        ))
        conn.commit()
        conn.close()

        if self.is_online and self.mongo_db is not None:
            try:
                data['updated_at'] = now
                self.mongo_db.apis.update_one({'name': data['name']}, {'$set': data}, upsert=True)
            except: pass

    def delete_api(self, api_id: int):
        """Soft delete entry"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT name FROM apis WHERE id = ?', (api_id,))
        res = cursor.fetchone()
        name = res[0] if res else None
        
        cursor.execute('UPDATE apis SET is_active = 0, is_synced = 0 WHERE id = ?', (api_id,))
        conn.commit()
        conn.close()

        if self.is_online and self.mongo_db is not None and name:
            try:
                self.mongo_db.apis.update_one({'name': name}, {'$set': {'is_active': 0}})
            except: pass

    def get_all_apis(self) -> List[Dict]:
        """Fetch all active keys from local SQLite"""
        conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM apis WHERE is_active = 1 ORDER BY name ASC')
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

class APITester(QMainWindow):
    def __init__(self):
        super().__init__()
        self.db_manager = DatabaseManager()
        self.current_id = None
        self.init_ui()
        self.load_list()

    def init_ui(self):
        self.setWindowTitle("API Key Vault")
        self.setGeometry(100, 100, 900, 600)
        self.setStyleSheet("""
            QMainWindow { background-color: #121212; }
            QWidget { color: #e0e0e0; font-family: 'Segoe UI', sans-serif; font-size: 14px; }
            QLineEdit, QTextEdit, QComboBox { background-color: #1e1e1e; border: 1px solid #333; padding: 8px; border-radius: 4px; }
            QPushButton { background-color: #3d8af7; color: white; padding: 10px; border-radius: 4px; font-weight: bold; }
            QPushButton:hover { background-color: #4a9eff; }
            QListWidget { background-color: #1e1e1e; border: 1px solid #333; }
            QListWidget::item:selected { background-color: #2c3e50; border-left: 4px solid #3d8af7; }
        """)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)

        # List Panel
        left = QVBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search keys...")
        self.search.textChanged.connect(self.load_list)
        left.addWidget(self.search)

        self.list_widget = QListWidget()
        self.list_widget.itemClicked.connect(self.load_details)
        left.addWidget(self.list_widget)

        add_btn = QPushButton("+ Add New Entry")
        add_btn.setStyleSheet("background-color: #27ae60;")
        add_btn.clicked.connect(self.clear_form)
        left.addWidget(add_btn)
        layout.addLayout(left, 1)

        # Form Panel
        right = QVBoxLayout()
        group = QGroupBox("Key Details")
        form = QFormLayout(group)
        
        self.name_input = QLineEdit()
        form.addRow("Service Name:", self.name_input)
        
        self.cat_input = QComboBox()
        self.cat_input.addItems(["General", "Production", "Development", "Personal"])
        form.addRow("Category:", self.cat_input)
        
        self.body_input = QTextEdit()
        self.body_input.setPlaceholderText("Paste API Key/Token here...")
        form.addRow("Key/Token:", self.body_input)
        
        self.desc_input = QTextEdit()
        self.desc_input.setMaximumHeight(80)
        form.addRow("Notes:", self.desc_input)
        
        right.addWidget(group)

        actions = QHBoxLayout()
        copy_btn = QPushButton("Copy to Clipboard")
        copy_btn.setStyleSheet("background-color: #f39c12;")
        copy_btn.clicked.connect(self.copy_key)
        
        save_btn = QPushButton("Save Entry")
        save_btn.clicked.connect(self.save_entry)
        
        actions.addWidget(copy_btn)
        actions.addWidget(save_btn)
        right.addLayout(actions)

        self.del_btn = QPushButton("Delete Entry")
        self.del_btn.setStyleSheet("background-color: #c0392b;")
        self.del_btn.clicked.connect(self.delete_entry)
        self.del_btn.setEnabled(False)
        right.addWidget(self.del_btn)
        
        layout.addLayout(right, 2)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.update_status()

    def update_status(self):
        online = self.db_manager.is_online
        self.status.showMessage("✓ Cloud Connected" if online else "⚠ Offline Mode")
        self.status.setStyleSheet("color: #2ecc71;" if online else "color: #e74c3c;")

    def load_list(self):
        query = self.search.text().lower()
        items = self.db_manager.get_all_apis()
        self.list_widget.clear()
        for item in items:
            if query in item['name'].lower():
                list_item = QListWidgetItem(item['name'])
                list_item.setData(Qt.ItemDataRole.UserRole, item['id'])
                self.list_widget.addItem(list_item)

    def load_details(self, item):
        self.current_id = item.data(Qt.ItemDataRole.UserRole)
        items = self.db_manager.get_all_apis()
        data = next((i for i in items if i['id'] == self.current_id), None)
        if data:
            self.name_input.setText(data['name'])
            self.cat_input.setCurrentText(data['category'])
            self.body_input.setText(data['body'])
            self.desc_input.setText(data['description'])
            self.del_btn.setEnabled(True)

    def clear_form(self):
        self.current_id = None
        self.name_input.clear()
        self.body_input.clear()
        self.desc_input.clear()
        self.del_btn.setEnabled(False)
        self.list_widget.clearSelection()

    def copy_key(self):
        QApplication.clipboard().setText(self.body_input.toPlainText())
        self.status.showMessage("Copied!", 2000)

    def save_entry(self):
        name = self.name_input.text().strip()
        if not name: return
        data = {'name': name, 'body': self.body_input.toPlainText(), 
                'category': self.cat_input.currentText(), 'description': self.desc_input.toPlainText()}
        if self.current_id:
            self.db_manager.update_api(self.current_id, data) # type: ignore
        else:
            self.db_manager.add_api(data)
        self.load_list()
        self.status.showMessage("Saved!", 2000)

    def delete_entry(self):
        if not self.current_id: return
        if QMessageBox.question(self, "Confirm", "Delete this key?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.db_manager.delete_api(self.current_id) # type: ignore
            self.clear_form()
            self.load_list()

if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    ex = APITester()
    ex.show()
    sys.exit(app.exec())