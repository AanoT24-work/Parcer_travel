import sqlite3
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional
from travel_parser.utils.logger import logger
from travel_parser.config import get_config

def get_db_path() -> Path:
    config = get_config()
    db_path = Path(config.reports_dir) / "bot_stats.db"
    return db_path

def init_db() -> None:
    """Инициализация базы данных и создание таблиц, если они не существуют."""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    
    try:
        with sqlite3.connect(db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS searches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    country TEXT,
                    hotel TEXT,
                    nights INTEGER,
                    adults INTEGER,
                    total_offers INTEGER,
                    matched_hotels INTEGER,
                    employer_wins INTEGER,
                    avg_discount_rub REAL
                )
            ''')
            conn.commit()
            logger.info(f"Database initialized at {db_path}")
    except Exception as e:
        logger.error(f"Error initializing database: {e}")

def log_search(
    user_id: int, 
    username: Optional[str], 
    country: str, 
    hotel: Optional[str],
    nights: int,
    adults: int,
    total_offers: int,
    matched_hotels: int,
    employer_wins: int,
    avg_discount_rub: float
) -> None:
    """Сохранение информации о совершенном поиске."""
    try:
        with sqlite3.connect(get_db_path()) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO searches (
                    user_id, username, timestamp, country, hotel, nights, adults, 
                    total_offers, matched_hotels, employer_wins, avg_discount_rub
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                user_id, 
                username, 
                datetime.now().isoformat(sep=" ", timespec="seconds"),
                country,
                hotel or "Все отели",
                nights,
                adults,
                total_offers,
                matched_hotels,
                employer_wins,
                avg_discount_rub
            ))
            conn.commit()
    except Exception as e:
        logger.error(f"Error logging search: {e}")

def get_summary_stats() -> Dict[str, Any]:
    """Получение общих показателей статистики."""
    try:
        with sqlite3.connect(get_db_path()) as conn:
            cursor = conn.cursor()
            
            cursor.execute("SELECT COUNT(DISTINCT user_id) FROM searches")
            unique_users = cursor.fetchone()[0] or 0
            
            cursor.execute("SELECT COUNT(id) FROM searches")
            total_searches = cursor.fetchone()[0] or 0
            
            cursor.execute("SELECT SUM(total_offers) FROM searches")
            total_offers = cursor.fetchone()[0] or 0
            
            cursor.execute("SELECT SUM(employer_wins) FROM searches")
            total_wins = cursor.fetchone()[0] or 0
            
            cursor.execute("SELECT SUM(matched_hotels) FROM searches")
            total_matched = cursor.fetchone()[0] or 0
            
            return {
                "unique_users": unique_users,
                "total_searches": total_searches,
                "total_offers": total_offers,
                "total_wins": total_wins,
                "total_matched": total_matched,
            }
    except Exception as e:
        logger.error(f"Error fetching summary stats: {e}")
        return {}

def get_recent_searches(limit: int = 5) -> List[Dict[str, Any]]:
    """Получение последних поисковых запросов."""
    try:
        with sqlite3.connect(get_db_path()) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT username, timestamp, country, hotel, matched_hotels
                FROM searches
                ORDER BY timestamp DESC
                LIMIT ?
            ''', (limit,))
            
            rows = cursor.fetchall()
            return [dict(row) for row in rows]
    except Exception as e:
        logger.error(f"Error fetching recent searches: {e}")
        return []
