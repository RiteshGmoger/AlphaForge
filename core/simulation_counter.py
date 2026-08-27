"""Legacy-compatible local count backed by header-authoritative quota truth."""

import logging
import sqlite3
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict
from pathlib import Path

try:
    from .worldquant.quota_model import SimulationQuotaModel
    from .worldquant.rate_limit import GLOBAL_RATE_LIMIT_STORE
except ImportError:  # top-level ``core`` launch mode
    from core.worldquant.quota_model import SimulationQuotaModel
    from core.worldquant.rate_limit import GLOBAL_RATE_LIMIT_STORE

logger = logging.getLogger(__name__)

# EST timezone (UTC-5)
EST = timezone(timedelta(hours=-5))


class SimulationCounter:
    """
    Tracks the legacy local attempt count without inventing a platform limit.

    B1 REPLACES THIS: the source of truth is now the injected quota model, which
    only learns limit/remaining values from X-Ratelimit-* response headers.
    """
    
    def __init__(self, db_path: str = "generation_two_backtests.db", quota_model=None, quartermaster=None):
        """
        Initialize simulation counter

        Args:
            db_path: Path to SQLite database
            quota_model: Optional quota model. The default binds to the process-wide
                rate-limit store, which is where ``SimulatorTester`` and
                ``TemplateGenerator.make_api_request()`` capture every observed
                ``X-Ratelimit-*`` triple. Without that binding the counter can never
                see a real observation and quota stays UNKNOWN forever.
        """
        self.db_path = db_path
        self.quota_model = quota_model or SimulationQuotaModel(store=GLOBAL_RATE_LIMIT_STORE)
        self.quartermaster = quartermaster
        self.create_tables()
    
    def create_tables(self):
        """Create simulation tracking table"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS simulation_count (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date_est TEXT NOT NULL,
                count INTEGER DEFAULT 0,
                last_warning_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(date_est)
            )
        ''')
        
        conn.commit()
        conn.close()
        logger.info("Simulation counter table created")
    
    def get_est_date(self) -> str:
        """Get current date in EST timezone (YYYY-MM-DD)"""
        now_est = datetime.now(EST)
        return now_est.strftime('%Y-%m-%d')
    
    def get_today_count(self) -> int:
        """Get simulation count for today (EST)"""
        today = self.get_est_date()
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT count FROM simulation_count 
            WHERE date_est = ?
        ''', (today,))
        
        row = cursor.fetchone()
        conn.close()
        
        return row[0] if row else 0
    
    def increment_count(self) -> Dict[str, any]:
        """
        Increment simulation count for today
        
        Returns:
            Dict with:
                - count: Current count
                - limit_reached: True only when observed remaining is exhausted
                - warning_needed: True when an observed limit is at least 80% used
                - can_simulate: False while quota is unknown
        """
        today = self.get_est_date()
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Insert or update count
        cursor.execute('''
            INSERT INTO simulation_count (date_est, count, updated_at)
            VALUES (?, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(date_est) DO UPDATE SET
                count = count + 1,
                updated_at = CURRENT_TIMESTAMP
        ''', (today,))
        
        # Get updated count
        cursor.execute('''
            SELECT count, last_warning_count 
            FROM simulation_count 
            WHERE date_est = ?
        ''', (today,))
        
        row = cursor.fetchone()
        conn.commit()
        conn.close()
        
        count = row[0] if row else 0
        last_warning = row[1] if row and len(row) > 1 else 0
        
        if self.quartermaster is not None:
            capacity = self.quartermaster.capacity()
            limit = capacity.quota_limit
            remaining = capacity.quota_remaining
        else:
            limit = self.quota_model.limit()
            remaining = self.quota_model.remaining()
        warning_threshold = int(limit * 0.8) if limit is not None else None
        used = (limit - remaining) if limit is not None and remaining is not None else None
        limit_reached = remaining == 0
        warning_needed = bool(
            warning_threshold is not None and used is not None
            and used >= warning_threshold and last_warning < warning_threshold
        )
        can_simulate = remaining is not None and remaining > 0
        
        # Mark warning as sent if needed
        if warning_needed:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE simulation_count 
                SET last_warning_count = ?
                WHERE date_est = ?
            ''', (count, today))
            conn.commit()
            conn.close()
        
        return {
            'count': count,
            'limit_reached': limit_reached,
            'warning_needed': warning_needed,
            'can_simulate': can_simulate
        }
    
    def can_simulate(self) -> bool:
        """Check if we can submit more simulations today"""
        if self.quartermaster is not None:
            remaining = self.quartermaster.capacity().quota_remaining
            return remaining is not None and remaining > self.quartermaster.capacity().safety_floor
        remaining = self.quota_model.remaining()
        return remaining is not None and remaining > 0

    def observe_headers(self, headers):
        """Pass a real response-header observation to the quota model."""
        if self.quartermaster is not None:
            return self.quartermaster.observe_headers(headers)
        return self.quota_model.observe_headers(headers)
    
    def get_status(self) -> Dict[str, any]:
        """Get current simulation status"""
        count = self.get_today_count()
        if self.quartermaster is not None:
            capacity = self.quartermaster.capacity()
            limit = capacity.quota_limit
            remaining = capacity.quota_remaining
        else:
            limit = self.quota_model.limit()
            remaining = self.quota_model.remaining()
        warning_threshold = int(limit * 0.8) if limit is not None else None
        used = (limit - remaining) if limit is not None and remaining is not None else None
        return {
            'count': count,
            'limit': limit,
            'remaining': remaining,
            'warning_threshold': warning_threshold,
            'can_simulate': remaining is not None and remaining > 0,
            'limit_reached': remaining == 0,
            'warning_needed': bool(warning_threshold is not None and used is not None and used >= warning_threshold),
            'quota_source': 'x-ratelimit-* response header' if limit is not None or remaining is not None else 'UNKNOWN',
        }
