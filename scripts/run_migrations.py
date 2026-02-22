"""
Migration runner with retry logic and exponential backoff.
Ensures alembic migrations run before FastAPI starts.
Fails fast if migrations cannot complete after max retries.
"""
import logging
import os
import subprocess
import sys
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - MIGRATION - %(levelname)s - %(message)s"
)
logger = logging.getLogger("run_migrations")

# Configuration from environment variables
INITIAL_RETRY_DELAY = float(os.getenv("MIGRATION_RETRY_DELAY", "3"))
MAX_RETRIES = int(os.getenv("MIGRATION_MAX_RETRIES", "10"))
BACKOFF_MULTIPLIER = float(os.getenv("MIGRATION_BACKOFF_MULTIPLIER", "1.5"))


def _log_environment():
    """Log relevant database environment variables (for debugging)."""
    logger.info("=" * 70)
    logger.info("Database Environment Info:")
    
    db_url = os.getenv("DATABASE_URL", "NOT SET")
    # Mask password in logs
    if "@" in db_url:
        try:
            user_part, host_part = db_url.split("@", 1)
            if ":" in user_part:
                user, _ = user_part.rsplit(":", 1)
                db_url_masked = f"{user}:***@{host_part}"
            else:
                db_url_masked = db_url
        except:
            db_url_masked = db_url
    else:
        db_url_masked = db_url
    
    logger.info(f"  DATABASE_URL: {db_url_masked}")
    logger.info(f"  USE_CLOUD_SQL_CONNECTOR: {os.getenv('USE_CLOUD_SQL_CONNECTOR', 'NOT SET')}")
    logger.info(f"  CLOUD_SQL_CONNECTION_NAME: {os.getenv('CLOUD_SQL_CONNECTION_NAME', 'NOT SET')}")
    logger.info(f"  MIGRATION_MAX_RETRIES: {MAX_RETRIES}")
    logger.info(f"  MIGRATION_RETRY_DELAY: {INITIAL_RETRY_DELAY}s (initial)")
    logger.info(f"  MIGRATION_BACKOFF_MULTIPLIER: {BACKOFF_MULTIPLIER}x")
    logger.info("=" * 70)


def run_migrations():
    """Run alembic upgrade head with retry logic and exponential backoff."""
    
    _log_environment()
    logger.info("Starting database migration runner...")

    retry_delay = INITIAL_RETRY_DELAY
    total_wait_time = 0

    for attempt in range(1, MAX_RETRIES + 1):
        logger.info(f"[{attempt}/{MAX_RETRIES}] Running Alembic migrations...")
        
        try:
            result = subprocess.run(
                ["alembic", "upgrade", "head"],
                capture_output=True,
                text=True,
                timeout=30
            )
            
            if result.returncode == 0:
                logger.info("✅ Migration SUCCESS!")
                if result.stdout:
                    logger.info(f"Alembic output:\n{result.stdout}")
                return True
            else:
                logger.warning(
                    f"❌ Migration attempt {attempt} failed with return code {result.returncode}"
                )
                if result.stdout:
                    logger.warning(f"STDOUT: {result.stdout}")
                if result.stderr:
                    logger.warning(f"STDERR: {result.stderr}")
                
                if attempt < MAX_RETRIES:
                    next_delay = retry_delay * BACKOFF_MULTIPLIER
                    logger.info(
                        f"⏳ Retrying in {retry_delay:.1f}s "
                        f"(attempt {attempt + 1}/{MAX_RETRIES}, next delay: {next_delay:.1f}s)..."
                    )
                    time.sleep(retry_delay)
                    retry_delay = next_delay
                    total_wait_time += retry_delay
                
        except subprocess.TimeoutExpired:
            logger.warning(f"❌ Migration attempt {attempt} timed out (30s)")
            if attempt < MAX_RETRIES:
                logger.info(f"⏳ Retrying in {retry_delay:.1f}s...")
                time.sleep(retry_delay)
                retry_delay = retry_delay * BACKOFF_MULTIPLIER
                total_wait_time += retry_delay
        
        except FileNotFoundError as exc:
            logger.error(f"❌ Alembic binary not found: {exc}")
            logger.error("Please ensure alembic is installed in requirements.txt")
            return False
        
        except Exception as e:
            logger.error(f"❌ Unexpected error on attempt {attempt}: {e}", exc_info=True)
            if attempt < MAX_RETRIES:
                logger.info(f"⏳ Retrying in {retry_delay:.1f}s...")
                time.sleep(retry_delay)
                retry_delay = retry_delay * BACKOFF_MULTIPLIER
                total_wait_time += retry_delay

    # All retries exhausted
    logger.critical("=" * 70)
    logger.critical("❌ MIGRATION FAILED AFTER ALL RETRIES!")
    logger.critical(f"Total wait time: {total_wait_time:.1f}s, Attempts: {MAX_RETRIES}")
    logger.critical("Database schema may be out of sync.")
    logger.critical("Application cannot continue without successful migration.")
    logger.critical("SOLUTION: Run manual migration or check database connection.")
    logger.critical("=" * 70)
    
    return False


def main():
    try:
        success = run_migrations()
        if not success:
            logger.critical("Unable to apply migrations after retries. Exiting.")
            sys.exit(1)
        
        logger.info("✅ Migration complete. FastAPI will now start.")
        
        # Start FastAPI with uvicorn
        import uvicorn
        logger.info("Starting FastAPI application...")
        uvicorn.run(
            "app.main:app",
            host="0.0.0.0",
            port=8080,
            log_level="info"
        )
        
    except KeyboardInterrupt:
        logger.warning("Migration interrupted by user.")
        sys.exit(130)
    except Exception as e:
        logger.critical(f"Unexpected error in migration runner: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
