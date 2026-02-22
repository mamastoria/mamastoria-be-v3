#!/usr/bin/env python3
"""
Check database tables using direct connection
"""
import os
import sys
import logging
from sqlalchemy import create_engine, text, inspect

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def check_database():
    """Check database schema"""
    
    # Get database URL from environment
    db_url = os.environ.get("DATABASE_URL", "")
    if not db_url:
        logger.error("DATABASE_URL not set")
        return False
    
    logger.info(f"Connecting to database...")
    
    try:
        # For Cloud SQL, we need the connector
        use_connector = os.environ.get("USE_CLOUD_SQL_CONNECTOR", "").lower() == "true"
        
        if use_connector:
            from cloud_sql_python_connector import Connector
            import sqlalchemy
            
            connector = Connector()
            
            def getconn():
                return connector.connect(
                    os.environ.get("CLOUD_SQL_CONNECTION_NAME", ""),
                    "pg8000",
                    user=os.environ.get("DB_USER", "postgres"),
                    password=os.environ.get("DB_PASSWORD", ""),
                    db=os.environ.get("DB_NAME", "nanobanana_db"),
                )
            
            engine = sqlalchemy.create_engine(
                "postgresql+pg8000://",
                creator=getconn,
            )
        else:
            engine = create_engine(db_url)
        
        # Get tables
        inspector = inspect(engine)
        tables = inspector.get_table_names()
        
        logger.info(f"\n✅ Tables found ({len(tables)}):")
        for table in sorted(tables):
            logger.info(f"  • {table}")
        
        # Check comics table
        if 'comics' in tables:
            logger.info(f"\n📋 Comics table columns:")
            columns = inspector.get_columns('comics')
            for col in columns:
                col_type = str(col['type'])
                nullable = "✓" if col['nullable'] else "✗"
                logger.info(f"  • {col['name']:40} {col_type:20} [nullable={nullable}]")
            
            logger.info(f"\nTotal columns: {len(columns)}")
            
            # Check if language column exists
            col_names = {c['name'] for c in columns}
            if 'language' in col_names:
                logger.info("✅ language column EXISTS")
            else:
                logger.warning("❌ language column MISSING")
        else:
            logger.error("❌ comics table not found!")
            return False
        
        engine.dispose()
        return True
        
    except Exception as e:
        logger.error(f"Error: {e}", exc_info=True)
        return False

if __name__ == '__main__':
    success = check_database()
    sys.exit(0 if success else 1)
