#!/usr/bin/env python3
"""
Safe migration script to add language column to comics table.
Handles both fresh deployments and existing databases.
"""

import sys
import logging
from datetime import datetime
from sqlalchemy import text, inspect, Column, String
from sqlalchemy.exc import OperationalError, ProgrammingError

# Add parent dir to path so we can import app
sys.path.insert(0, '/app')

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def safe_add_language_column():
    """
    Safely add language column to comics table.
    Handles three scenarios:
    1. Fresh DB - column doesn't exist, add it
    2. Existing DB - column exists, skip
    3. Partial state - handle gracefully
    """
    try:
        from app.core.database import get_db_engine
        engine = get_db_engine()
        
        logger.info("=" * 70)
        logger.info("Starting safe language migration...")
        logger.info("=" * 70)
        
        # Step 1: Check if column exists
        logger.info("\n[STEP 1] Checking if language column exists...")
        inspector = inspect(engine)
        
        if not inspector.has_table('comics'):
            logger.error("❌ comics table does not exist!")
            return False
        
        columns = {col['name'] for col in inspector.get_columns('comics')}
        
        if 'language' in columns:
            logger.info("✅ language column already exists - skipping migration")
            
            # Verify all rows have values (not null)
            with engine.begin() as connection:
                result = connection.execute(
                    text("SELECT COUNT(*) as null_count FROM comics WHERE language IS NULL")
                )
                null_count = result.scalar()
                
                if null_count > 0:
                    logger.warning(f"⚠️  Found {null_count} comics with NULL language - fixing...")
                    connection.execute(
                        text("UPDATE comics SET language='id' WHERE language IS NULL")
                    )
                    logger.info(f"✅ Updated {null_count} comics to language='id'")
            
            return True
        
        # Step 2: Add the column (with server_default for safety)
        logger.info("\n[STEP 2] Adding language column...")
        
        with engine.begin() as connection:
            # Add column with server_default - this makes it safe for existing rows
            logger.info("   - Adding column with server_default='id'...")
            sql = """
            ALTER TABLE comics 
            ADD COLUMN language VARCHAR(10) DEFAULT 'id' NOT NULL;
            """
            try:
                connection.execute(text(sql))
                logger.info("✅ Successfully added language column")
            except (OperationalError, ProgrammingError) as e:
                # Column might already exist with different definition
                if "already exists" in str(e) or "duplicate" in str(e).lower():
                    logger.info("ℹ️  Column already exists (different definition) - investigating...")
                    
                    # Try to update existing column definition
                    try:
                        connection.execute(
                            text("UPDATE comics SET language='id' WHERE language IS NULL")
                        )
                        logger.info("✅ Updated NULL values in language column")
                        return True
                    except Exception as e2:
                        logger.error(f"❌ Failed to fix existing column: {e2}")
                        return False
                else:
                    raise
        
        # Step 3: Verify migration
        logger.info("\n[STEP 3] Verifying migration...")
        
        inspector = inspect(engine)
        columns = {col['name']: col for col in inspector.get_columns('comics')}
        
        if 'language' not in columns:
            logger.error("❌ language column not found after migration!")
            return False
        
        col_def = columns['language']
        logger.info(f"   - Type: {col_def['type']}")
        logger.info(f"   - Nullable: {col_def['nullable']}")
        logger.info(f"   - Default: {col_def['default']}")
        
        # Verify no NULL values
        with engine.begin() as connection:
            result = connection.execute(
                text("SELECT COUNT(*) as total, COUNT(language) as with_lang FROM comics")
            )
            total, with_lang = result.fetchone()
            
            if total == with_lang or total == 0:
                logger.info(f"✅ All {total} comics have language values")
            else:
                null_count = total - with_lang
                logger.warning(f"⚠️  Found {null_count} comics with NULL language - fixing...")
                connection.execute(
                    text("UPDATE comics SET language='id' WHERE language IS NULL")
                )
                logger.info(f"✅ Fixed {null_count} comics")
        
        logger.info("\n" + "=" * 70)
        logger.info("✅ Migration completed successfully!")
        logger.info("=" * 70)
        
        # Summary stats
        with engine.begin() as connection:
            result = connection.execute(
                text("SELECT language, COUNT(*) as count FROM comics GROUP BY language")
            )
            logger.info("\nLanguage distribution:")
            for lang, count in result:
                logger.info(f"   - {lang or 'NULL'}: {count} comics")
        
        return True
        
    except ImportError as e:
        logger.error(f"❌ Import error (database modules not available): {e}")
        logger.info("   This is OK if running before app initialization")
        return False
    
    except Exception as e:
        logger.error(f"❌ Migration failed: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
        return False


if __name__ == '__main__':
    try:
        success = safe_add_language_column()
        sys.exit(0 if success else 1)
    except KeyboardInterrupt:
        logger.info("\n⚠️  Migration interrupted by user")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
