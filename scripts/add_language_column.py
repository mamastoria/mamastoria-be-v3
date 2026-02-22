#!/usr/bin/env python3
"""
Direct SQL helper to add language column to comics table if it doesn't exist.
Use app's database connection (respects Cloud SQL connector setup).
Non-blocking: if it fails, still allow FastAPI to start.
"""

import sys
import logging
import signal
from sqlalchemy import text, inspect

# Add parent dir to path so we can import app
sys.path.insert(0, '/app')

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class TimeoutException(Exception):
    pass

def timeout_handler(signum, frame):
    raise TimeoutException("Operation timed out")

def add_language_column_if_missing():
    """Add language column to comics table if it doesn't exist"""
    
    # Set 20 second timeout for this entire operation
    signal.signal(signal.SIGALRM, timeout_handler)
    signal.alarm(20)
    
    try:
        logger.info("Getting database engine...")
        from app.core.database import get_db_engine
        
        engine = get_db_engine()
        
        # Check if column exists
        logger.info("Checking if language column exists...")
        inspector = inspect(engine)
        columns = {col['name'] for col in inspector.get_columns('comics')}
        
        if 'language' in columns:
            logger.info("✅ language column already exists")
            signal.alarm(0)  # Cancel alarm
            return True
        
        logger.info("Adding language column...")
        
        # Add the column
        with engine.begin() as connection:
            sql = """
            ALTER TABLE comics 
            ADD COLUMN language VARCHAR(10) DEFAULT 'id';
            """
            connection.execute(text(sql))
            logger.info("✅ Successfully added language column")
        
        signal.alarm(0)  # Cancel alarm
        return True
        
    except TimeoutException:
        logger.warning("⚠️ Operation timed out - continuing anyway")
        signal.alarm(0)
        return False
    except Exception as e:
        logger.warning(f"⚠️ {type(e).__name__}: {e} - continuing anyway")
        signal.alarm(0)
        return False

if __name__ == '__main__':
    try:
        add_language_column_if_missing()
        # Always allow FastAPI to start
        sys.exit(0)
    except Exception as e:
        logger.error(f"Unexpected: {e}")
        sys.exit(0)
