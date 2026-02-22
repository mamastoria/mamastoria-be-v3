"""
MamaStoria Comics API - FastAPI Application
Converted from Laravel PHP to Python FastAPI
"""
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pathlib import Path
from app.core.config import settings

# Create FastAPI application
app = FastAPI(
    title=settings.APP_NAME,
    description="API untuk platform pembuatan komik dengan AI",
    version="2.0.2",
    docs_url="/docs",
    redoc_url="/redoc"
)

# FORCE LOG TO VERIFY DEPLOYMENT VERSION
print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
print("!!! DEPLOYMENT VERSION: HARDCODED DOKU FIX ACTIVE (REV 2) !!!")
print("!!! IF YOU SEE THIS, THE NEW CODE IS RUNNING              !!!")
print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")

# Global Exception Handler to ensure CORS headers are always present on 500 errors
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import traceback
    error_detail = f"Global Error: {str(exc)}"
    print(error_detail) # Log to console/cloud logging
    traceback.print_exc()
    
    # Get origin for safe CORS — allow all localhost (any port) + production domains
    import re
    origin = request.headers.get("origin", "")
    localhost_pattern = re.compile(r'^https?://(localhost|127\.0\.0\.1)(:\d+)?$')
    production_origins = ["https://mamastoria.com", "https://www.mamastoria.com", "https://app.mamastoria.com"]
    is_allowed = bool(localhost_pattern.match(origin)) or origin in production_origins
    cors_origin = origin if is_allowed else production_origins[0]
    
    return JSONResponse(
        status_code=500,
        content={"ok": False, "error": "Internal Server Error", "detail": error_detail},
        headers={
            "Access-Control-Allow-Origin": cors_origin,
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "*",
        }
    )

# Configure CORS
# Using allow_origin_regex so ALL localhost ports are allowed automatically.
# Flutter Web uses random ports (5000, 8080, 50103, etc) - regex handles all of them.
ALLOWED_ORIGINS = [
    # Production
    "https://mamastoria.com",
    "https://www.mamastoria.com",
    "https://app.mamastoria.com",
]

ALLOWED_ORIGIN_REGEX = r"https?://(localhost|127\.0\.0\.1)(:\d+)?"

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=ALLOWED_ORIGIN_REGEX,  # Allow ALL localhost ports (Flutter Web random ports)
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["*"],
)


# Health check endpoint
@app.get("/debug-root")
async def debug_root():
    return {"ok": True, "message": "Root debugging works"}

@app.get("/", tags=["Health"])
async def root():
    """Root endpoint - health check"""
    return {
        "ok": True,
        "message": f"Welcome to {settings.APP_NAME} API",
        "version": "2.0.2",
        "environment": settings.APP_ENV
    }

@app.get("/version", tags=["Health"])
async def check_version():
    """Verify currently deployed version and Doku Config"""
    from app.core.config import settings
    # Force reload settings to be sure
    from app.utils.doku import doku_client
    doku_client._refresh_settings()
    
    return {
        "ok": True,
        "commit": "FORCE_DOKU_V2", 
        "doku_config": {
            "client_id_masked": f"{doku_client.client_id[:8]}...",
            "is_production": doku_client.is_production,
            "base_url": doku_client.base_url
        }
    }


@app.get("/health", tags=["Health"])
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "app": settings.APP_NAME,
        "environment": settings.APP_ENV
    }


@app.get("/health/db", tags=["Health"])
async def db_health_check():
    """Database connection health check"""
    from app.core.database import get_engine
    from sqlalchemy import text
    
    result = {
        "status": "unknown",
        "error": None
    }
    
    try:
        engine = get_engine()
        # Test actual connection
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            result["status"] = "connected"
            
    except Exception as e:
        result["status"] = "disconnected"
        result["error"] = str(e)
    
    return result


# Import routers
from app.api import auth, master_data, users, comics, comments, likes, history, subscriptions, notifications, analytics, comic_generator, commissions, withdrawals, referrals, worker, comic_requests, downloads, config_app, follows, public, admin, jobs

# Dev endpoint for testing (bypass auth in dev mode)
@app.post("/api/v1/auth/dev-login", tags=["Development"])
async def dev_login(credentials: dict):
    """
    Development mode login - bypasses DB and auth checks
    Use for testing UI without full database setup
    
    Request body: {"identifier": "test@example.com", "password": "anypassword"}
    """
    if settings.APP_ENV != "development":
        return {"ok": False, "error": "Dev endpoints only available in development mode"}
    
    # Return mock token and user for dev testing
    mock_token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIiwiZXhwIjoyNzQ0NzExMTIwfQ.dev-token-for-testing"
    
    return {
        "ok": True,
        "message": "Dev login successful",
        "data": {
            "user": {
                "id_users": "1",
                "full_name": "Test User",
                "phone_number": "+6287825785182",
                "email": credentials.get("identifier", "test@mamastoria.com"),
                "is_verified": True,
                "created_at": "2024-01-01T00:00:00"
            },
            "tokens": {
                "access_token": mock_token,
                "refresh_token": mock_token,
                "token_type": "bearer"
            }
        }
    }

@app.post("/api/v1/auth/google/dev-verify-token", tags=["Development"])
async def dev_google_login(token_data: dict):
    """
    Development mode Google login - bypasses Google verification
    Use for testing Google login UI without internet/Firebase
    
    Request body: {"id_token": "any-string"}
    """
    if settings.APP_ENV != "development":
        return {"ok": False, "error": "Dev endpoints only available in development mode"}
    
    # Return mock token and Google user for dev testing
    mock_token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIiwiZXhwIjoyNzQ0NzExMTIwfQ.dev-token-for-testing"
    
    return {
        "ok": True,
        "message": "Dev Google login successful",
        "data": {
            "user": {
                "id_users": "1",
                "full_name": "Google Test User",
                "phone_number": "google_1234567890",
                "email": "testuser@gmail.com",
                "is_verified": True,
                "login_method": "google",
                "external_id": "dev-google-id-123",
                "profile_photo_path": "https://via.placeholder.com/150",
                "created_at": "2024-01-01T00:00:00"
            },
            "tokens": {
                "access_token": mock_token,
                "refresh_token": mock_token,
                "token_type": "bearer"
            }
        }
    }

# Include routers
try:
    from app.api import auth, auth_extend, master_data, users, comics, comments, likes, history, subscriptions, notifications, analytics, comic_generator, commissions, withdrawals, referrals, worker, comic_requests, downloads, config_app, follows, public, admin, jobs, regeneration

    app.include_router(admin.setup_router, tags=["Setup"])  # NO AUTH - for initial setup
    app.include_router(admin.worker_router, tags=["Worker"])
    app.include_router(comic_generator.router, tags=["Comic Generator"]) # Mixed paths (api + viewer)
    app.include_router(public.router, prefix="/api/v1/public", tags=["Public"]) # Public endpoints without auth
    app.include_router(auth.router, prefix="/api/v1/auth", tags=["Authentication"])
    app.include_router(auth_extend.router, prefix="/api/v1/auth", tags=["Authentication"])
    app.include_router(users.router, prefix="/api/v1", tags=["Users"])
    app.include_router(master_data.router, prefix="/api/v1", tags=["Master Data"])
    app.include_router(history.router, prefix="/api/v1", tags=["History"])
    app.include_router(comics.router, prefix="/api/v1", tags=["Comics"])
    app.include_router(comments.router, prefix="/api/v1", tags=["Comments"])
    app.include_router(likes.router, prefix="/api/v1", tags=["Likes"])
    app.include_router(subscriptions.router, prefix="/api/v1", tags=["Subscriptions"])
    app.include_router(notifications.router, prefix="/api/v1", tags=["Notifications"])
    app.include_router(analytics.router, prefix="/api/v1", tags=["Analytics"])
    app.include_router(commissions.router, prefix="/api/v1", tags=["Commissions"])
    app.include_router(withdrawals.router, prefix="/api/v1", tags=["Withdrawals"])
    app.include_router(referrals.router, prefix="/api/v1", tags=["Referrals"])
    app.include_router(comic_requests.router, prefix="/api/v1", tags=["Comic Requests"])
    app.include_router(downloads.router, prefix="/api/v1", tags=["Downloads"])
    app.include_router(config_app.router, prefix="/api/v1", tags=["Configs"])
    app.include_router(follows.router, prefix="/api/v1", tags=["Follows"])
    app.include_router(worker.router, prefix="/tasks", tags=["Worker"])
    app.include_router(regeneration.router, tags=["Regeneration"])
    app.include_router(jobs.router, tags=["Job Queue"])
    app.include_router(admin.router)
    app.include_router(admin.worker_router)
    app.include_router(admin.setup_router)

except Exception as e:
    import traceback
    print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
    print("CRITICAL ERROR DURING STARTUP - ROUTER IMPORT FAILED")
    print(str(e))
    traceback.print_exc()
    print("!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!")
    
    # Define fallback endpoints to prevent container crash
    @app.get("/api/v1/{rest_of_path:path}")
    def fallback_api(rest_of_path: str):
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": "Critical Startup Error",
                "detail": str(e),
                "type": type(e).__name__
            }
        )


@app.on_event("startup")
async def startup_event():
    """Run startup tasks including DB schema patching and language field migration"""
    print("Starting up MamaStoria API...")
    
    # Run database migrations
    try:
        print("[MIGRATION] Checking database schema...")
        from sqlalchemy import text, inspect
        from app.core.database import get_engine
        
        engine = get_engine()
        inspector = inspect(engine)
        
        # Helper function to safely add columns
        def safe_add_column(connection, table_name, column_name, column_def):
            """Add column if it doesn't exist - idempotent"""
            try:
                sql = f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def};"
                connection.execute(text(sql))
                print(f"[MIGRATION] ✅ Added column {table_name}.{column_name}")
            except Exception as e:
                if "already exists" in str(e) or "duplicate column" in str(e):
                    print(f"[MIGRATION] ℹ️ Column {table_name}.{column_name} already exists")
                else:
                    print(f"[MIGRATION] ⚠️ Error adding {table_name}.{column_name}: {e}")
        
        # CHECK 1: sponsor_watermarks table
        if not inspector.has_table('sponsor_watermarks'):
            print("[MIGRATION] Creating sponsor_watermarks table...")
            with engine.begin() as connection:
                sql = """
                CREATE TABLE sponsor_watermarks (
                    id_sponsor SERIAL PRIMARY KEY,
                    sponsor_name VARCHAR(255) NOT NULL,
                    sponsor_code VARCHAR(255) NOT NULL UNIQUE,
                    description VARCHAR(500),
                    logo_url VARCHAR(500) NOT NULL,
                    logo_path VARCHAR(500) NOT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                    created_by VARCHAR(255)
                );
                CREATE INDEX ix_sponsor_watermarks_sponsor_name ON sponsor_watermarks(sponsor_name);
                CREATE INDEX ix_sponsor_watermarks_sponsor_code ON sponsor_watermarks(sponsor_code);
                CREATE INDEX ix_sponsor_watermarks_is_active ON sponsor_watermarks(is_active);
                """
                connection.execute(text(sql))
            print("[MIGRATION] ✅ sponsor_watermarks table created")
        else:
            print("[MIGRATION] ✅ sponsor_watermarks table exists")
        
        # CHECK 2: Premium system columns on users table
        if inspector.has_table('users'):
            user_columns = {col['name'] for col in inspector.get_columns('users')}
            
            # Check for missing premium columns
            columns_to_add = {
                'sponsor_watermark_id': 'INTEGER',
                'is_premium': 'BOOLEAN NOT NULL DEFAULT FALSE',
                'premium_uses_remaining': 'INTEGER NOT NULL DEFAULT 0',
                'premium_activated_at': 'TIMESTAMP WITH TIME ZONE',
                'language': "VARCHAR(10) DEFAULT 'id'",
                'custom_watermark_path': 'VARCHAR'
            }
            
            with engine.begin() as connection:
                for col_name, col_def in columns_to_add.items():
                    if col_name not in user_columns:
                        safe_add_column(connection, 'users', col_name, col_def)
                
                # Add foreign key if not exists (wrapped in try-except)
                try:
                    sql = """
                    ALTER TABLE users ADD CONSTRAINT fk_users_sponsor_watermark_id
                    FOREIGN KEY (sponsor_watermark_id) REFERENCES sponsor_watermarks(id_sponsor) ON DELETE SET NULL;
                    """
                    connection.execute(text(sql))
                    print("[MIGRATION] ✅ Added foreign key constraint")
                except Exception as e:
                    if "already exists" in str(e):
                        print("[MIGRATION] ℹ️ Foreign key constraint already exists")
                    else:
                        print(f"[MIGRATION] ℹ️ Skipping foreign key: {e}")
                
                # Create indexes (wrapped in try-except)
                for index_name, index_col in [
                    ("ix_users_sponsor_watermark_id", "sponsor_watermark_id"),
                    ("ix_users_is_premium", "is_premium"),
                    ("ix_users_premium_activated_at", "premium_activated_at")
                ]:
                    try:
                        sql = f"CREATE INDEX {index_name} ON users({index_col});"
                        connection.execute(text(sql))
                        print(f"[MIGRATION] ✅ Created index {index_name}")
                    except Exception as e:
                        if "already exists" in str(e):
                            print(f"[MIGRATION] ℹ️ Index {index_name} already exists")
                        else:
                            print(f"[MIGRATION] ℹ️ Skipping index {index_name}")
            
            print("[MIGRATION] ✅ User table schema check complete")
        else:
            print("[MIGRATION] ℹ️ users table not found (OK if first startup)")
        
        # CHECK 3: language column on comics table
        if inspector.has_table('comics'):
            columns = {col['name'] for col in inspector.get_columns('comics')}
            
            if 'language' not in columns:
                print("[MIGRATION] Adding language column to comics table...")
                with engine.begin() as connection:
                    safe_add_column(connection, 'comics', 'language', "VARCHAR(10) DEFAULT 'id' NOT NULL")
                    
                    # Fix any NULL values
                    try:
                        result = connection.execute(
                            text("SELECT COUNT(*) FROM comics WHERE language IS NULL")
                        )
                        null_count = result.scalar()
                        if null_count > 0:
                            print(f"[MIGRATION] ⚠️ Found {null_count} NULL values, setting to 'id'...")
                            connection.execute(
                                text("UPDATE comics SET language='id' WHERE language IS NULL")
                            )
                            print(f"[MIGRATION] ✅ Fixed {null_count} comics")
                    except:
                        pass
            else:
                print("[MIGRATION] ✅ language column already exists")
        else:
            print("[MIGRATION] ℹ️ comics table not found (OK if first startup)")
        
        # CHECK 4: Verify critical tables exist
        critical_tables = ['users', 'comics', 'comic_panels']
        for table in critical_tables:
            if inspector.has_table(table):
                col_count = len(inspector.get_columns(table))
                print(f"[MIGRATION] ✅ Table '{table}' exists with {col_count} columns")
            else:
                print(f"[MIGRATION] ℹ️ Table '{table}' not found (will be created by ORM)")
            
    except Exception as e:
        print(f"[MIGRATION] ⚠️ Warning during startup: {type(e).__name__}: {e}")
        print("[MIGRATION] ℹ️ Continuing startup (migration can be retried)")
        import traceback
        traceback.print_exc()
    
    print("[MIGRATION] Application startup event finished.")


# Mount static files at the END of all route definitions
from pathlib import Path
static_dir = Path(__file__).parent.parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    print(f"[OK] Static files mounted from {static_dir}")
else:
    print(f"[WARNING] Static directory not found: {static_dir}")


if __name__ == "__main__":
    import uvicorn
    import os
    # Get port from env (default 8080 for Cloud Run)
    port = int(os.environ.get("PORT", 8080))
    
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=port,
        reload=True
    )
