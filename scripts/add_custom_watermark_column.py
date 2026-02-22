#!/usr/bin/env python3
"""
Direct SQL helper to add custom_watermark_path column to users table if it doesn't exist.
Adapted for Windows (no signals).
"""

import sys
import logging
import time
from sqlalchemy import text, inspect

# Add parent dir to path so we can import app
sys.path.insert(0, '/app')
sys.path.insert(0, '.') # Also search current directory

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def add_custom_watermark_column_if_missing():
    """Add custom_watermark_path column to users table if it doesn't exist"""
    
    try:
        logger.info("Getting database engine...")
        try:
            from app.core.database import get_engine
        except ImportError:
            # Try adjusted path for script execution
            sys.path.append('..')
            from app.core.database import get_engine
        
        engine = get_engine()
        
        # Check if column exists
        logger.info("Checking if custom_watermark_path column exists in users table...")
        inspector = inspect(engine)
        columns = {col['name'] for col in inspector.get_columns('users')}
        
        if 'custom_watermark_path' in columns:
            logger.info("✅ custom_watermark_path column already exists")
            return True
        
        logger.info("Adding custom_watermark_path column...")
        
        # Add the column
        with engine.begin() as connection:
            # Check DB dialect
            dialect = engine.dialect.name
            
            sql = ""
            if dialect == 'postgresql':
                sql = "ALTER TABLE users ADD COLUMN IF NOT EXISTS custom_watermark_path VARCHAR"
            else:
                # Fallback / General SQL
                sql = "ALTER TABLE users ADD COLUMN custom_watermark_path VARCHAR(255)"
                
            connection.execute(text(sql))
            logger.info("✅ Successfully added custom_watermark_path column")
        
        return True
        
    except Exception as e:
        logger.error(f"❌ Error: {e}")
        return False

if __name__ == '__main__':
    try:
        success = add_custom_watermark_column_if_missing()
        if success:
            logger.info("Migration completed successfully")
            sys.exit(0)
        else:
            logger.error("Migration failed")
            sys.exit(1)
    except Exception as e:
        logger.error(f"Unexpected: {e}")
        sys.exit(1)
