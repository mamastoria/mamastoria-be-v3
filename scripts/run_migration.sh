#!/bin/bash
# Cloud Run migration task
# Jalankan ini di dalam container Cloud Run untuk apply migration

cd /app

echo "=========================================="
echo "Running Language Migration in Cloud Run"
echo "=========================================="

# Method 1: Using Alembic (if migration history is tracked)
echo "[1] Attempting migration with Alembic..."
python -m alembic upgrade head 2>&1
ALEMBIC_RESULT=$?

if [ $ALEMBIC_RESULT -eq 0 ]; then
    echo "✅ Alembic migration successful!"
    exit 0
fi

# Method 2: Using safe migration script
echo ""
echo "[2] Attempting migration with safe script..."
python scripts/safe_language_migration.py 2>&1
SCRIPT_RESULT=$?

if [ $SCRIPT_RESULT -eq 0 ]; then
    echo "✅ Safe migration successful!"
    exit 0
fi

# Method 3: Direct SQL migration
echo ""
echo "[3] Attempting direct SQL migration..."
python3 << 'PYTHON_EOF'
import sys
from sqlalchemy import text, inspect
from app.core.database import get_db_engine

try:
    engine = get_db_engine()
    
    # Check if column exists
    inspector = inspect(engine)
    columns = {col['name'] for col in inspector.get_columns('comics')}
    
    if 'language' in columns:
        print("✅ language column already exists")
        sys.exit(0)
    
    # Add the column
    print("Adding language column...")
    with engine.begin() as connection:
        sql = """
        ALTER TABLE comics 
        ADD COLUMN language VARCHAR(10) DEFAULT 'id' NOT NULL;
        """
        connection.execute(text(sql))
    
    print("✅ Successfully added language column")
    
    # Verify
    with engine.begin() as connection:
        result = connection.execute(
            text("SELECT language, COUNT(*) FROM comics GROUP BY language")
        )
        print("\nLanguage distribution:")
        for lang, count in result:
            print(f"  {lang}: {count} comics")
    
    sys.exit(0)
    
except Exception as e:
    print(f"❌ Migration failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

PYTHON_EOF

DIRECT_RESULT=$?

if [ $DIRECT_RESULT -eq 0 ]; then
    echo "✅ Direct SQL migration successful!"
    exit 0
fi

echo ""
echo "❌ All migration attempts failed!"
exit 1
