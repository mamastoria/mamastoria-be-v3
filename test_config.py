
from app.core.config import settings
import os

print(f"APP_ENV: {settings.APP_ENV}")
print(f"USE_MOCK_PAYMENT: {settings.USE_MOCK_PAYMENT}")
print(f"DOKU_IS_PRODUCTION: {settings.DOKU_IS_PRODUCTION}")

try:
    from app.core.config import Settings
    s = Settings()
    print("Settings loaded successfully")
except Exception as e:
    print(f"Failed to load Settings: {e}")
