#!/usr/bin/env python3
"""
Safe language migration using Cloud SQL Python Connector.
This runs locally but connects to production database safely using IAM auth.
"""

import sys
import logging
from sqlalchemy import text, inspect, create_engine
from sqlalchemy.exc import OperationalError, ProgrammingError

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def run_safe_migration():
    """Add language column to comics table using Cloud SQL connector"""
    
    try:
        # Try using Cloud SQL Python Connector (preferred for Cloud Run)
        try:
            from cloud_sql_python_connector import Connector, IPTypes
            
            logger.info("Using Cloud SQL Python Connector...")
            
            def getconn():
                connector = Connector(
                    ip_type=IPTypes.PUBLIC,
                    enable_iam_auth=True,
                )
                return connector.connect(
                    "nanobananacomic-482111:asia-southeast2:cloudsql-nanobanana-us",
                    "pg8000",
                    user="postgres",
                    db="nanobanana_db",
                )
            
            engine = create_engine(
                "postgresql+pg8000://",
                creator=getconn,
                pool_pre_ping=True,
            )
            
        except ImportError:
            # Fallback: try direct connection if Cloud SQL connector not available
            logger.info("Cloud SQL Connector not available, trying direct connection...")
            
            # Use environment variable or hardcoded connection (dev only)
            DATABASE_URL = "postgresql+pg8000://postgres:Aihebat%401@127.0.0.1:5433/nanobanana_db"
            engine = create_engine(DATABASE_URL, echo=False)
        
        # Test connection
        logger.info("Testing database connection...")
        with engine.begin() as conn:
            result = conn.execute(text("SELECT 1"))
            logger.info("✅ Database connection successful!")
        
        # Check if column exists
        logger.info("\n[STEP 1] Checking if language column exists...")
        inspector = inspect(engine)
        
        if not inspector.has_table('comics'):
            logger.error("❌ comics table does not exist!")
            return False
        
        columns = {col['name'] for col in inspector.get_columns('comics')}
        
        if 'language' in columns:
            logger.info("✅ language column already exists")
            
            # Verify no NULL values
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
                else:
                    logger.info(f"✅ All comics have language values (no NULLs)")
            
            return True
        
        # Add the column
        logger.info("\n[STEP 2] Adding language column...")
        
        with engine.begin() as connection:
            sql = """
            ALTER TABLE comics 
            ADD COLUMN language VARCHAR(10) DEFAULT 'id' NOT NULL;
            """
            try:
                connection.execute(text(sql))
                logger.info("✅ Successfully added language column")
            except (OperationalError, ProgrammingError) as e:
                if "already exists" in str(e) or "duplicate" in str(e).lower():
                    logger.info("ℹ️  Column already exists (different definition)")
                    return True
                else:
                    raise
        
        # Verify
        logger.info("\n[STEP 3] Verifying migration...")
        inspector = inspect(engine)
        columns = {col['name']: col for col in inspector.get_columns('comics')}
        
        if 'language' not in columns:
            logger.error("❌ language column not found after migration!")
            return False
        
        col_def = columns['language']
        logger.info(f"   Type: {col_def['type']}")
        logger.info(f"   Nullable: {col_def['nullable']}")
        
        # Check data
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
        
        # Summary
        logger.info("\n" + "=" * 70)
        logger.info("✅ MIGRATION COMPLETED SUCCESSFULLY!")
        logger.info("=" * 70)
        
        with engine.begin() as connection:
            result = connection.execute(
                text("SELECT language, COUNT(*) as count FROM comics GROUP BY language")
            )
            logger.info("\nLanguage distribution:")
            for lang, count in result:
                logger.info(f"   {lang or 'NULL'}: {count} comics")
        
        return True
        
    except ImportError as e:
        logger.error(f"❌ Import error: {e}")
        logger.info("   Make sure required packages are installed:")
        logger.info("   pip install cloud-sql-python-connector sqlalchemy pg8000")
        return False
    
    except Exception as e:
        logger.error(f"❌ Migration failed: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
        return False


if __name__ == '__main__':
    try:
        success = run_safe_migration()
        sys.exit(0 if success else 1)
    except KeyboardInterrupt:
        logger.info("\n⚠️  Migration interrupted")
        sys.exit(1)
