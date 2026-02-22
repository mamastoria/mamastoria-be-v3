"""
User Pydantic schemas for request/response validation
"""
from pydantic import BaseModel, EmailStr, Field, validator, ConfigDict
from typing import Optional
from datetime import datetime
from decimal import Decimal
from app.schemas.common import ORMConfig


# ============ Request Schemas ============

class UserRegister(BaseModel):
    """Schema for user registration"""
    full_name: str = Field(..., min_length=2, max_length=100)
    phone_number: str = Field(..., min_length=10, max_length=20)
    email: EmailStr = Field(..., description="User email address")
    password: str = Field(..., min_length=6)
    referral_code: Optional[str] = None  # Code of person who referred them
    language: Optional[str] = Field("id", description="Preferred language (id/en)")
    
    @validator('phone_number')
    def validate_phone(cls, v):
        # Remove non-numeric characters
        cleaned = ''.join(filter(str.isdigit, v))
        if not cleaned:
            raise ValueError('Phone number must contain digits')
        return cleaned


class UserLogin(BaseModel):
    """Schema for user login"""
    identifier: Optional[str] = Field(None, description="Email, phone number, or username")
    phone_number: Optional[str] = Field(None, description="Alternative to identifier")
    username: Optional[str] = Field(None, description="Username for admin login")
    password: str = Field(..., min_length=6)


class UserVerify(BaseModel):
    """Schema for OTP verification"""
    phone_number: str
    verification_code: str = Field(..., min_length=6, max_length=6)


class ResendVerification(BaseModel):
    """Schema for resending verification code"""
    phone_number: str


class ChangePassword(BaseModel):
    """Schema for changing password"""
    old_password: str
    new_password: str = Field(..., min_length=6)


class SendResetToken(BaseModel):
    """Schema for sending password reset token"""
    email: EmailStr


class CheckEmail(BaseModel):
    """Schema for checking email existence"""
    email: EmailStr


class VerifyResetToken(BaseModel):
    """Schema for verifying reset token"""
    email: EmailStr
    reset_token: str


class ResetPassword(BaseModel):
    """Schema for resetting password"""
    email: EmailStr
    reset_token: str
    new_password: str = Field(..., min_length=6)


class CheckVerificationCode(BaseModel):
    """Schema for checking verification code"""
    email: EmailStr
    verification_code: str = Field(..., min_length=6, max_length=6)


class SendOTP(BaseModel):
    """Schema for sending OTP to email"""
    email: EmailStr


class UpdateProfile(BaseModel):
    """Schema for updating profile details"""
    full_name: Optional[str] = Field(None, min_length=2, max_length=100)
    username: Optional[str] = Field(None, min_length=3, max_length=50)
    email: Optional[EmailStr] = None


class UpdateKredit(BaseModel):
    """Schema for updating user credits (Admin endpoint)"""
    amount: Decimal = Field(..., description="Amount to add/subtract") # Credits amount
    operation: str = Field(..., pattern="^(add|subtract)$", alias="type")
    description: Optional[str] = None
    
    model_config = ConfigDict(populate_by_name=True)


class UserKreditAmount(BaseModel):
    """Schema for user credit operations (simplified for user endpoints)"""
    amount: Decimal = Field(..., gt=0, description="Amount of credits")
    description: Optional[str] = Field(None, description="Optional description of the transaction")


class UpdateFCMToken(BaseModel):
    """Schema for updating FCM token"""
    fcm_token: str


class UpdateWatermark(BaseModel):
    """Schema for updating watermark preference"""
    watermark: bool


class GoogleTokenVerify(BaseModel):
    """Schema for Google OAuth token verification"""
    id_token: str
    language: Optional[str] = Field("id", description="Preferred language (id/en)")


# ============ Response Schemas ============

class UserBase(BaseModel):
    """Base user schema"""
    id_users: int
    full_name: str
    username: Optional[str]
    email: Optional[str]
    phone_number: str
    
    model_config = ORMConfig


class UserResponse(UserBase):
    """Full user response schema"""
    referral_code_id: str
    is_verified: bool
    region: Optional[str]
    city: Optional[str]
    role: str
    login_method: str
    kredit: Decimal
    balance: Decimal
    profile_photo_path: Optional[str]
    publish_quota: int
    watermark: bool
    previous_rating: Optional[int]
    previous_rating_name: Optional[str]
    custom_watermark_path: Optional[str]
    created_at: datetime
    updated_at: datetime
    
    model_config = ORMConfig


class UserPublic(UserBase):
    """Public user info (for comments, etc.)"""
    profile_photo_path: Optional[str]
    previous_rating: Optional[int]
    previous_rating_name: Optional[str]
    
    model_config = ORMConfig


class ProfileRating(BaseModel):
    """User profile rating response"""
    rating: Optional[int]
    rating_name: Optional[str]
    total_comics: int
    total_views: int
    total_likes: int


class ReferralCodeResponse(BaseModel):
    """Referral code response"""
    referral_code: str
    total_referrals: int
    total_bonus_earned: int


# ============ Premium System Schemas ============

class PremiumActivateRequest(BaseModel):
    """Schema for activating premium status"""
    payment_method: str = Field(..., description="Payment method (e.g., 'doku', 'manual')")
    payment_reference: Optional[str] = Field(None, description="Payment transaction reference")


class PremiumStatus(BaseModel):
    """Schema for premium status response"""
    is_premium: bool
    premium_uses_remaining: int  # 0-10
    premium_activated_at: Optional[datetime]
    remaining_comics_before_expiry: int  # How many comics can be made without watermark before premium expires
    
    model_config = ORMConfig


class RemoveWatermarkRequest(BaseModel):
    """Schema for removing watermark from a comic"""
    comic_id: int


class RemoveWatermarkResponse(BaseModel):
    """Schema for remove watermark response"""
    ok: bool
    message: str
    comic_id: int
    has_watermark_removed: bool
    remaining_premium_uses: int
    premium_status_lost: bool  # True if this was the last use
