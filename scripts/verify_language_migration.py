#!/usr/bin/env python3
"""
Verify language field was added to comics table successfully
"""
import sys
from sqlalchemy import text, inspect, create_engine

try:
    # Try importing from app first
    sys.path.insert(0, '/app')
    from app.core.database import get_engine
    engine = get_engine()
except:
    # Fallback to direct connection for local testing
    engine = create_engine(
        "postgresql+pg8000://postgres:Aihebat%401@127.0.0.1:5433/nanobanana_db"
    )

try:
    # Check column exists
    inspector = inspect(engine)
    columns = {col['name']: col for col in inspector.get_columns('comics')}
    
    if 'language' not in columns:
        print("❌ language column NOT FOUND")
        sys.exit(1)
    
    print("✅ Language column EXISTS")
    col_def = columns['language']
    print(f"   Type: {col_def['type']}")
    print(f"   Nullable: {col_def['nullable']}")
    
    # Check data distribution
    with engine.begin() as connection:
        # Total count
        result = connection.execute(
            text("SELECT COUNT(*) as total, COUNT(language) as with_lang FROM comics")
        )
        total, with_lang = result.fetchone()
        print(f"\n✅ Data verification:")
        print(f"   Total comics: {total}")
        print(f"   Comics with language: {with_lang}")
        
        if total > 0 and total == with_lang:
            print(f"   ✅ All {total} comics have language values (no NULLs)")
        elif total == 0:
            print(f"   ℹ️  Table is empty (OK for new deployment)")
        else:
            print(f"   ⚠️  Found {total - with_lang} NULLs")
        
        # Distribution
        result = connection.execute(
            text("SELECT language, COUNT(*) as count FROM comics GROUP BY language ORDER BY count DESC")
        )
        print(f"\n✅ Language distribution:")
        for lang, count in result:
            print(f"   {lang or 'NULL'}: {count}")
    
    print("\n✅ MIGRATION VERIFIED SUCCESSFULLY!")
    sys.exit(0)
    
except Exception as e:
    print(f"❌ Verification failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)
