"""
Authentication Service
Handles user registration, login, OTP verification, and token management
"""
from sqlalchemy.orm import Session
from sqlalchemy import or_
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple
import random
import string

from app.models.user import User
from decimal import Decimal
from app.models.referral import Referral
from app.models.config_app import Config
from app.models.notification import Notification
from app.core.security import (
    verify_password,
    get_password_hash,
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_verification_code
)
from app.core.config import settings


class AuthService:
    """Service for authentication operations"""
    
    @staticmethod
    def generate_referral_code() -> str:
        """Generate unique referral code: 2 random numbers + 2 random letters + 4 digits from timestamp"""
        # 2 random digits
        numbers = ''.join(random.choices(string.digits, k=2))

        # 2 random uppercase letters
        letters = ''.join(random.choices(string.ascii_uppercase, k=2))

        # 4 digits from current timestamp (last 4 digits of unix timestamp)
        import time
        timestamp = str(int(time.time()))[-4:]

        return numbers + letters + timestamp
    
    @staticmethod
    def create_user(
        db: Session,
        full_name: str,
        phone_number: str,
        password: str,
        email: Optional[str] = None,
        referral_code: Optional[str] = None,
        language: str = "id"
    ) -> User:
        """
        Create new user account
        
        Args:
            db: Database session
            full_name: User's full name
            phone_number: User's phone number (unique)
            password: Plain password (will be hashed)
            email: Optional email
            referral_code: Optional referral code from another user
            
        Returns:
            Created User object
        """
        # Generate unique referral code for this user
        while True:
            new_referral_code = AuthService.generate_referral_code()
            existing = db.query(User).filter(User.referral_code_id == new_referral_code).first()
            if not existing:
                break
        
        # Hash password
        try:
            hashed_password = get_password_hash(password)
        except Exception as e:
            # Debugging: Expose the actual length of the password being hashed
            raise ValueError(f"Password hashing failed. Password length: {len(password)}. First 5 chars: '{password[:5]}'. Original error: {str(e)}")
        
        
        # Validation for referral code if provided
        referrer = None
        if referral_code:
            referrer = db.query(User).filter(User.referral_code_id == referral_code).first()
            if not referrer:
                # Invalid referral code - we'll still create the user but without referral
                referral_code = None

        # Generate verification code
        verification_code = generate_verification_code()
        
        # Fetch free credit from config
        free_credit = Decimal("20.00")  # Default fallback
        try:
            config = db.query(Config).filter(Config.name_config == 'free_credit').first()
            if config and config.value_config:
                free_credit = Decimal(config.value_config)
        except Exception as e:
            print(f"Error fetching free credit config: {e}")

        # Create user
        user = User(
            full_name=full_name,
            phone_number=phone_number,
            email=email,
            password=hashed_password,
            referral_code_id=new_referral_code,
            referrals_for=referral_code,  # Code of person who referred them
            verification_code=verification_code,
            last_verification_sent_at=datetime.now(timezone.utc),
            is_verified=False,
            language=language,
            kredit=free_credit,
            balance=Decimal("0.00"),
            publish_quota=0
        )

        # TODO: Send verification code via SMS/WhatsApp
        print(f"Verification code for {phone_number}: {verification_code}")

        db.add(user)
        db.flush() # Generate ID without committing transaction

        # Create referral record if valid referral code was provided
        if referrer and referral_code:
            try:
                referral_record = Referral(
                    referrer_id=referrer.id_users,
                    referred_user_id=user.id_users
                )
                db.add(referral_record)
                db.flush()
            except Exception as e:
                # If adding referral fails (e.g. strict unique constraint), 
                # we log it but maybe we shouldn't fail the whole registration?
                # Or if we want strict atomicity, we let it fail and rollback in the caller or here.
                # Given user complained about weird errors, strict atomicity is safer to avoid 'half-created' users.
                raise e

        # Create notification for free credit
        try:
            if language == "en":
                title = "Free Credit! 🎉"
                message = f"Congratulations! You've received {free_credit} free credits to start your adventure in MamaStoria."
            else:
                title = "Kredit Gratis! 🎉"
                message = f"Selamat! Anda mendapatkan kredit gratis sebesar {free_credit} untuk memulai petualangan Anda di MamaStoria."

            notification = Notification(
                user_id=user.id_users,
                type="system",
                title=title,
                message=message,
                data=f'{{"kredit": {float(free_credit)}}}'
            )
            db.add(notification)
        except Exception as e:
            print(f"Error creating free credit notification: {e}")

        db.commit()
        db.refresh(user)

        return user
    
    @staticmethod
    @staticmethod
    def authenticate_user(
        db: Session,
        identifier: str,
        password: str
    ) -> Optional[User]:
        """
        Authenticate user by email/phone/username and password
        
        Args:
            db: Database session
            identifier: Email, phone number, or username
            password: Plain password
            
        Returns:
            User object if authenticated, None otherwise
        """
        # Find user by email, phone, or username
        user = db.query(User).filter(
            or_(
                User.email == identifier,
                User.phone_number == identifier,
                User.username == identifier
            )
        ).first()
        
        if not user:
            return None

        
        # Verify password
        if not verify_password(password, user.password):
            return None
        
        return user
    
    @staticmethod
    def verify_otp(
        db: Session,
        phone_number: str,
        verification_code: str
    ) -> Tuple[bool, Optional[str]]:
        """
        Verify OTP code
        
        Args:
            db: Database session
            phone_number: User's phone number
            verification_code: OTP code to verify
            
        Returns:
            Tuple of (success: bool, message: Optional[str])
        """
        user = db.query(User).filter(User.phone_number == phone_number).first()
        
        if not user:
            return False, "User not found"
        
        if user.is_verified:
            return False, "User already verified"
        
        if user.verification_code != verification_code:
            return False, "Invalid verification code"
        
        # Check if code expired (15 minutes)
        if user.last_verification_sent_at:
            expiry_time = user.last_verification_sent_at + timedelta(minutes=15)
            if datetime.now(timezone.utc) > expiry_time:
                return False, "Verification code expired"
        
        # Mark user as verified
        user.is_verified = True
        user.verification_code = None
        db.commit()
        
        return True, "User verified successfully"
    
    @staticmethod
    def resend_verification_code(
        db: Session,
        phone_number: str
    ) -> Tuple[bool, Optional[str]]:
        """
        Resend verification code
        
        Args:
            db: Database session
            phone_number: User's phone number
            
        Returns:
            Tuple of (success: bool, message: Optional[str])
        """
        user = db.query(User).filter(User.phone_number == phone_number).first()
        
        if not user:
            return False, "User not found"
        
        if user.is_verified:
            return False, "User already verified"
        
        # Check rate limit (1 minute)
        if user.last_verification_sent_at:
            next_allowed = user.last_verification_sent_at + timedelta(minutes=1)
            if datetime.now(timezone.utc) < next_allowed:
                return False, "Please wait before requesting new code"
        
        # Generate new code
        new_code = generate_verification_code()
        user.verification_code = new_code
        user.last_verification_sent_at = datetime.now(timezone.utc)
        db.commit()
        
        # TODO: Send via SMS/WhatsApp
        print(f"New verification code for {phone_number}: {new_code}")
        
        return True, "Verification code sent"
    
    @staticmethod
    def create_tokens(user: User) -> dict:
        """
        Create access and refresh tokens for user
        
        Args:
            user: User object
            
        Returns:
            Dict with access_token, refresh_token, token_type, expires_in
        """
        access_token = create_access_token(data={"sub": str(user.id_users)})
        refresh_token = create_refresh_token(data={"sub": str(user.id_users)})
        
        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
        }
    
    @staticmethod
    def refresh_access_token(refresh_token: str) -> Optional[dict]:
        """
        Create new access and refresh tokens from refresh token (Sliding Session)
        
        Args:
            refresh_token: Refresh token string
            
        Returns:
            Dict with new access_token, refresh_token, and expires_in, or None if invalid
        """
        payload = decode_token(refresh_token)
        
        if not payload or payload.get("type") != "refresh":
            return None
        
        user_id = payload.get("sub")
        if not user_id:
            return None
        
        # Create new access token AND new refresh token (sliding session)
        new_access_token = create_access_token(data={"sub": user_id})
        new_refresh_token = create_refresh_token(data={"sub": user_id})
        
        return {
            "access_token": new_access_token,
            "refresh_token": new_refresh_token,
            "token_type": "bearer",
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
        }
    
    @staticmethod
    def update_fcm_token(
        db: Session,
        user: User,
        fcm_token: str
    ) -> User:
        """
        Update user's FCM token for push notifications
        
        Args:
            db: Database session
            user: User object
            fcm_token: FCM token string
            
        Returns:
            Updated User object
        """
        user.fcm_token = fcm_token
        db.commit()
        db.refresh(user)
        return user
