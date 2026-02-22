
import os
import sys
from sqlalchemy import create_engine, text
import bcrypt
import secrets

# Use local proxy connection
DATABASE_URL = "postgresql://postgres:Nanobanana2024SuperSecure@127.0.0.1:5433/nanobanana_db"

def create_admin():
    print(f"Connecting to {DATABASE_URL}...")
    try:
        engine = create_engine(DATABASE_URL)
        
        # Admin credentials
        PHONE = "0811814563"
        PASSWORD = "admin123"
        FULL_NAME = "Founder Mamastoria"
        KREDIT = 999999
        
        # Hash password
        password_hash = bcrypt.hashpw(PASSWORD.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        referral_code = secrets.token_hex(4).upper()
        
        with engine.connect() as conn:
            print("Connected! Checking for user...")
            
            # Check if user exists
            result = conn.execute(
                text("SELECT id_users, role FROM users WHERE phone_number = :phone"),
                {"phone": PHONE}
            ).fetchone()
            
            if result:
                user_id, current_role = result
                print(f"User exists (ID: {user_id}, Role: {current_role})")
                
                # Update to admin role
                conn.execute(
                    text("UPDATE users SET role = 'admin', kredit = :kredit WHERE id_users = :id"),
                    {"kredit": KREDIT, "id": user_id}
                )
                conn.commit()
                print(f"✅ User {PHONE} updated to admin role with {KREDIT} credits")
            else:
                # Create new admin user
                print("User not found. Creating new admin user...")
                conn.execute(
                    text("""
                        INSERT INTO users (
                            phone_number, password, full_name, kredit, 
                            is_verified, referral_code_id, role, created_at, updated_at
                        ) VALUES (
                            :phone, :password, :full_name, :kredit,
                            true, :referral_code, 'admin', NOW(), NOW()
                        )
                    """),
                    {
                        "phone": PHONE,
                        "password": password_hash,
                        "full_name": FULL_NAME,
                        "kredit": KREDIT,
                        "referral_code": referral_code
                    }
                )
                conn.commit()
                print(f"✅ Admin user created successfully!")
                print(f"   Phone: {PHONE}")
                print(f"   Password: {PASSWORD}")
    
    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    create_admin()
