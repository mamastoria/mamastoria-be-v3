"""
User model - SQLAlchemy ORM
Converted from Laravel User model
"""
from sqlalchemy import Column, Integer, String, Boolean, DateTime, BigInteger, Text, Numeric, ForeignKey
from decimal import Decimal
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base


class User(Base):
    """User model for authentication and profile management"""
    
    __tablename__ = "users"
    
    # Primary Key
    id_users = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    # Basic Info
    full_name = Column(String, nullable=False)
    username = Column(String, unique=True, nullable=True, index=True)
    email = Column(String, unique=True, nullable=True, index=True)
    phone_number = Column(String, unique=True, nullable=False, index=True)
    password = Column(String, nullable=False)
    
    # Referral System
    referral_code_id = Column(String, unique=True, nullable=False, index=True)
    referrals_for = Column(String, nullable=True)  # Code of referrer
    
    # Verification
    verification_code = Column(String, nullable=True)
    is_verified = Column(Boolean, default=False, nullable=False)
    last_verification_sent_at = Column(DateTime(timezone=True), nullable=True)
    
    # Additional Data
    region = Column(String, nullable=True)
    city = Column(String, nullable=True)
    timezone = Column(String, default='Asia/Jakarta', nullable=False)
    role = Column(String, default='creator', nullable=False)
    login_method = Column(String, default='mobile', nullable=False)
    external_id = Column(String, nullable=True)  # For Google OAuth
    language = Column(String(10), default='id', nullable=False, server_default='id')  # 'en' or 'id'
    
    # Credits & Balance
    kredit = Column(Numeric(12, 2), default=Decimal("0.00"), nullable=False)
    balance = Column(Numeric(12, 2), default=Decimal("0.00"), nullable=False)
    
    # Profile
    profile_photo_path = Column(String, nullable=True)
    
    # Subscription
    publish_quota = Column(Integer, default=0, nullable=False)
    watermark = Column(Boolean, default=True, nullable=False)
    sponsor_watermark_id = Column(Integer, ForeignKey('sponsor_watermarks.id_sponsor'), nullable=True)  # Selected sponsor logo
    
    # Premium System (Watermark Removal)
    is_premium = Column(Boolean, default=False, nullable=False)
    premium_uses_remaining = Column(Integer, default=0, nullable=False)  # 0-10 uses
    premium_activated_at = Column(DateTime(timezone=True), nullable=True)  # When premium was activated
    custom_watermark_path = Column(String, nullable=True)  # URL to custom user watermark
    
    # Rating System
    previous_rating = Column(Integer, nullable=True)
    previous_rating_name = Column(String, nullable=True)
    
    # FCM Token for notifications
    fcm_token = Column(Text, nullable=True)
    
    # Remember Token (for sessions)
    remember_token = Column(String, nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    
    # Relationships
    sponsor_watermark = relationship("SponsorWatermark", back_populates="users")
    
    comics = relationship("Comic", back_populates="user", cascade="all, delete-orphan")
    comments = relationship("Comment", back_populates="user", cascade="all, delete-orphan")
    subscriptions = relationship("Subscription", back_populates="user", cascade="all, delete-orphan")
    notifications = relationship("Notification", back_populates="user", cascade="all, delete-orphan")
    commissions = relationship("Commission", back_populates="user", cascade="all, delete-orphan")
    transactions = relationship("Transaction", back_populates="user", cascade="all, delete-orphan")
    
    # New relationships for cascading deletes
    comic_requests = relationship("ComicRequest", back_populates="user", cascade="all, delete-orphan")
    credit_transactions = relationship("CreditTransaction", back_populates="user", cascade="all, delete-orphan")
    withdrawals = relationship("Withdrawal", back_populates="user", cascade="all, delete-orphan")
    payment_transactions = relationship("PaymentTransaction", back_populates="user", cascade="all, delete-orphan")
    regenerate_history = relationship("ComicRegenerateHistory", back_populates="triggered_by_user", cascade="all, delete-orphan")

    # Referral relationships
    referrals_made = relationship("Referral", foreign_keys="Referral.referrer_id", back_populates="referrer", cascade="all, delete-orphan")
    referrals_received = relationship("Referral", foreign_keys="Referral.referred_user_id", back_populates="referred_user", cascade="all, delete-orphan")
    
    # Many-to-Many relationships
    liked_comics = relationship(
        "Comic",
        secondary="comic_user",
        back_populates="liked_by_users"
    )
    
    
    read_comics = relationship(
        "Comic",
        secondary="comic_views",
        back_populates="viewed_by_users"
    )

    # Follow system
    followers = relationship(
        "Follow", 
        foreign_keys="Follow.following_id", 
        back_populates="following_user", 
        cascade="all, delete-orphan"
    )
    
    following = relationship(
        "Follow", 
        foreign_keys="Follow.follower_id", 
        back_populates="follower", 
        cascade="all, delete-orphan"
    )
    
    def __repr__(self):
        return f"<User(id={self.id_users}, username={self.username}, email={self.email})>"
    
    @property
    def is_active(self) -> bool:
        """Check if user is active (verified)"""
        return self.is_verified
    
    @property
    def has_active_subscription(self) -> bool:
        """Check if user has active subscription"""
        # This will be implemented when we add subscription logic
        return False
