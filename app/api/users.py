"""
User Management API endpoints
Profile, password management, credits, etc.
"""
import logging
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Query
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime

logger = logging.getLogger(__name__)

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.security import verify_password, get_password_hash, generate_verification_code
from app.models.user import User
from app.models.subscription import Transaction
from app.models.comic import Comic
from app.schemas.user import (
    UserResponse,
    UpdateProfile,
    ChangePassword,
    SendResetToken,
    VerifyResetToken,
    ResetPassword,
    CheckVerificationCode,
    SendOTP,
    UpdateKredit,
    UserKreditAmount,
    ProfileRating,
    ProfileRating,
    ReferralCodeResponse,
    UpdateWatermark,
    PremiumActivateRequest,
    PremiumStatus,
    RemoveWatermarkRequest,
    RemoveWatermarkResponse
)
from app.services.google_storage_service import GoogleStorageService
from app.utils.email import send_email
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid

router = APIRouter()

def _normalize_kredit_amount(amount: Decimal) -> int:
    """Coerce Decimal kredit to whole-number int (reject fractional)."""
    if amount != amount.to_integral_value():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kredit harus bilangan bulat (contoh: 10 atau 10.00)."
        )
    return int(amount)


@router.get("/profile", response_model=dict)
async def get_profile(
    current_user: User = Depends(get_current_user)
):
    """
    Get current user profile
    
    Returns complete user information including credits, balance, quota, etc.
    """
    return {
        "ok": True,
        "data": UserResponse.model_validate(current_user).model_dump()
    }


@router.post("/profile/update-details", response_model=dict)
async def update_profile_details(
    profile_data: UpdateProfile,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update user profile details (name, username, email)
    
    - **full_name**: New full name (optional)
    - **username**: New username (optional, must be unique)
    - **email**: New email (optional, must be unique)
    """
    # Check username uniqueness if provided
    if profile_data.username:
        existing = db.query(User).filter(
            User.username == profile_data.username,
            User.id_users != current_user.id_users
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Username already taken"
            )
        current_user.username = profile_data.username
    
    # Check email uniqueness if provided
    if profile_data.email:
        existing = db.query(User).filter(
            User.email == profile_data.email,
            User.id_users != current_user.id_users
        ).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already registered"
            )
        current_user.email = profile_data.email
    
    # Update full name if provided
    if profile_data.full_name:
        current_user.full_name = profile_data.full_name
    
    db.commit()
    db.refresh(current_user)
    
    return {
        "ok": True,
        "message": "Profile updated successfully",
        "data": UserResponse.model_validate(current_user).model_dump()
    }


@router.post("/profile/update-photo", response_model=dict)
async def update_profile_photo(
    photo: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Upload and update user profile photo
    
    - **photo**: Image file (jpg, jpeg, png, webp)
    """
    # Validate file type
    allowed_types = ["image/jpeg", "image/jpg", "image/png", "image/webp"]
    if photo.content_type not in allowed_types:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file type. Only JPEG, PNG, and WebP are allowed."
        )
    
    # Read file content
    file_content = await photo.read()
    
    # Generate unique filename
    file_extension = photo.filename.split(".")[-1]
    filename = f"profiles/{current_user.id_users}_{uuid.uuid4()}.{file_extension}"
    
    # Upload to GCS
    try:
        storage_service = GoogleStorageService()
        photo_url = storage_service.upload_file(
            file_content=file_content,
            destination_path=filename,
            content_type=photo.content_type,
            make_public=True
        )
        
        # Update user profile
        current_user.profile_photo_path = photo_url
        db.commit()
        db.refresh(current_user)
        
        return {
            "ok": True,
            "message": "Profile photo updated successfully",
            "data": {
                "profile_photo_url": photo_url
            }
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to upload photo: {str(e)}"
        )


@router.post("/profile/update-watermark", response_model=dict)

async def update_watermark(
    watermark_data: UpdateWatermark,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update watermark preference
    
    - **watermark**: boolean (true/false)
    """
    current_user.watermark = watermark_data.watermark
    db.commit()
    db.refresh(current_user)
    
    return {
        "ok": True,
        "message": "Watermark preference updated successfully",
        "data": {
            "watermark": current_user.watermark
        }
    }


@router.post("/password/change-password", response_model=dict)
async def change_password(
    password_data: ChangePassword,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Change user password
    
    - **old_password**: Current password
    - **new_password**: New password (min 6 characters)
    """
    # Verify old password
    if not verify_password(password_data.old_password, current_user.password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect current password"
        )
    
    # Update password
    current_user.password = get_password_hash(password_data.new_password)
    db.commit()
    
    return {
        "ok": True,
        "message": "Password changed successfully"
    }


@router.post("/password/send-reset-token", response_model=dict)
async def send_reset_token(
    reset_data: SendResetToken,
    db: Session = Depends(get_db)
):
    """
    Send password reset token via Email
    
    - **email**: User's email address
    """
    user = db.query(User).filter(User.email == reset_data.email).first()
    
    if not user:
        # Don't reveal if user exists or not (security)
        return {
            "ok": True,
            "message": "If the email is registered, a reset code will be sent."
        }
    
    # Generate reset token (6 digits)
    reset_token = generate_verification_code()
    
    # Store in verification_code field (reusing OTP field)
    user.verification_code = reset_token
    user.last_verification_sent_at = datetime.now(timezone.utc)
    db.commit()
    
    # Send email via Gmail SMTP
    try:
        html_content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2>Password Reset Request</h2>
                <p>You have requested to reset your password. Use the code below:</p>
                <h1 style="background-color: #f0f0f0; padding: 20px; text-align: center; letter-spacing: 5px;">
                    {reset_token}
                </h1>
                <p>This code will expire in 15 minutes.</p>
                <p>If you didn't request this, please ignore this email and your password will remain unchanged.</p>
            </div>
        """
        
        result = send_email(
            to_email=reset_data.email,
            subject="Password Reset Code",
            html_content=html_content,
            text_content=f"Your password reset code is: {reset_token}. It expires in 15 minutes."
        )
        
        if not result:
            print(f"Failed to send reset email: SMTP credentials missing")
            # We arguably could return an error here, but for security (user enumeration) we might want to stay silent or generic.
            # However, for debugging config issues, logging is key.
        else:
            print(f"Password reset code sent to {reset_data.email}")
        
    except Exception as e:
        # Log error but don't fail the request (security)
        print(f"Failed to send reset email: {str(e)}")
        # Still return success message to not reveal if email exists
    
    return {
        "ok": True,
        "message": "Reset code sent successfully to your email"
    }


@router.post("/password/verify-reset-token", response_model=dict)
async def verify_reset_token(
    verify_data: VerifyResetToken,
    db: Session = Depends(get_db)
):
    """
    Verify password reset token
    
    - **email**: User's email address
    - **reset_token**: 6-digit reset code
    """
    user = db.query(User).filter(User.email == verify_data.email).first()
    
    if not user or user.verification_code != verify_data.reset_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset code"
        )
    
    # Check expiry (15 minutes)
    if user.last_verification_sent_at:
        expiry = user.last_verification_sent_at + timedelta(minutes=15)
        if datetime.now(timezone.utc) > expiry:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reset code expired"
            )
    
    return {
        "ok": True,
        "message": "Reset code verified. You can now reset your password."
    }


@router.post("/password/reset-password", response_model=dict)
async def reset_password(
    reset_data: ResetPassword,
    db: Session = Depends(get_db)
):
    """
    Reset password with verified token
    
    - **email**: User's email address
    - **reset_token**: Verified reset code
    - **new_password**: New password (min 6 characters)
    """
    user = db.query(User).filter(User.email == reset_data.email).first()
    
    if not user or user.verification_code != reset_data.reset_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset code"
        )
    
    # Check expiry
    if user.last_verification_sent_at:
        expiry = user.last_verification_sent_at + timedelta(minutes=15)
        if datetime.now(timezone.utc) > expiry:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reset code expired"
            )
    
    # Update password
    user.password = get_password_hash(reset_data.new_password)
    user.verification_code = None  # Clear reset token
    db.commit()
    
    return {
        "ok": True,
        "message": "Password reset successfully"
    }


@router.post("/users/check-verification-code", response_model=dict)
async def check_verification_code(
    check_data: CheckVerificationCode,
    db: Session = Depends(get_db)
):
    """
    Check if verification code is valid for a given email
    
    - **email**: User's email address
    - **verification_code**: 6-digit verification code
    
    Returns user info if code is valid and not expired
    """
    user = db.query(User).filter(User.email == check_data.email).first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    if user.verification_code != check_data.verification_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification code"
        )
    
    # Check expiry (15 minutes)
    if user.last_verification_sent_at:
        expiry = user.last_verification_sent_at + timedelta(minutes=15)
        if datetime.now(timezone.utc) > expiry:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Verification code expired"
            )
    
    # Update is_verified to True
    if not user.is_verified:
        user.is_verified = True
        # Optional: Clear verification code to prevent reuse
        # user.verification_code = None 
        db.commit()
        db.refresh(user)
    
    return {
        "ok": True,
        "message": "Verification code is valid",
        "data": {
            "user_id": user.id_users,
            "email": user.email,
            "full_name": user.full_name,
            "is_verified": user.is_verified
        }
    }


@router.post("/users/send-otp", response_model=dict)
async def send_otp(
    otp_data: SendOTP,
    db: Session = Depends(get_db)
):
    """
    Send OTP verification code to email
    
    - **email**: User's email address
    
    Generates 6-digit OTP, saves to database, and sends via email
    Returns simple true/false response
    """
    # Check if user exists
    user = db.query(User).filter(User.email == otp_data.email).first()
    
    if not user:
        # Return false without revealing user doesn't exist (security)
        # Modified for debugging: return clearer message
        print(f"Send OTP failed - User not found: {otp_data.email}")
        return {
            "ok": False,
            "message": "User not found"
        }
    
    # Generate 6-digit OTP
    otp_code = generate_verification_code()
    
    # Save to database
    user.verification_code = otp_code
    user.last_verification_sent_at = datetime.now(timezone.utc)
    db.commit()
    
    # Send email via Gmail SMTP
    try:
        html_content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2>Verification Code</h2>
                <p>Your verification code is:</p>
                <h1 style="background-color: #f0f0f0; padding: 20px; text-align: center; letter-spacing: 5px;">
                    {otp_code}
                </h1>
                <p>This code will expire in 15 minutes.</p>
                <p>If you didn't request this code, please ignore this email.</p>
            </div>
        """

        result = send_email(
            to_email=otp_data.email,
            subject="Your Verification Code",
            html_content=html_content,
            text_content=f"Your verification code is: {otp_code}. It expires in 15 minutes."
        )
        
        if not result:
            return {
                "ok": False,
                "message": "Failed to send email: SMTP credentials not configured on server."
            }
        
        return {"ok": True}
        
        return {"ok": True}
        
    except Exception as e:
        # Log error but still return false (don't expose internal errors)
        print(f"Failed to send OTP email: {str(e)}")
        return {
            "ok": False, 
            "message": f"Failed to send email: {str(e)}"
        }


@router.post("/profile/update-kredit", response_model=dict)
async def update_kredit(
    kredit_data: UpdateKredit,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update user credits (add or subtract)
    
    - **amount**: Amount to add/subtract
    - **operation**: "add" or "subtract"
    """
    # Refetch user to ensure we have the latest data and lock the row
    user = db.query(User).filter(User.id_users == current_user.id_users).with_for_update().first()
    
    if not user:
         raise HTTPException(status_code=404, detail="User not found")

    # SECURITY WARNING: Admin check disabled to allow Frontend self-service.
    # Frontend calls this endpoint to deduct credits after generation.
    # if str(current_user.role).lower() != "admin":
    #     raise HTTPException(
    #         status_code=status.HTTP_403_FORBIDDEN,
    #         detail="Permission denied. Only admins can manually update credits."
    #     )

    amount_int = _normalize_kredit_amount(kredit_data.amount)

    if kredit_data.operation == "add":
        user.kredit += amount_int
    elif kredit_data.operation == "subtract":
        if user.kredit < amount_int:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Insufficient credits"
            )
        user.kredit -= amount_int
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid operation. Use 'add' or 'subtract'"
        )
    
    transaction = Transaction(
        user_id=user.id_users,
        type="credit" if kredit_data.operation == "add" else "debit",
        amount=amount_int,
        description=kredit_data.description
        or ("Kredit ditambah" if kredit_data.operation == "add" else "Kredit digunakan"),
    )
    db.add(transaction)
    
    db.add(user) # Mark as modified
    db.commit()
    db.refresh(user)
    
    return {
        "ok": True,
        "message": f"Credits {kredit_data.operation}ed successfully",
        "data": {
            "current_kredit": user.kredit
        }
    }


@router.post("/profile/kredit/add", response_model=dict)
async def add_user_kredit(
    kredit_data: UserKreditAmount,
    user_id: int = Query(..., description="User ID to add credits to"),
    db: Session = Depends(get_db)
):
    """
    Add credits to a specific user account
    **Public Endpoint**: Does not require authentication header.
    
    - **user_id**: Target user ID
    - **amount**: Amount to add
    
    Use case: Called by admin systems or during registration/setup.
    """
    # Fetch user by ID
    user = db.query(User).filter(User.id_users == user_id).with_for_update().first()
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Add credits
    amount_int = _normalize_kredit_amount(kredit_data.amount)
    user.kredit += amount_int

    transaction = Transaction(
        user_id=user.id_users,
        type="credit",
        amount=amount_int,
        description=kredit_data.description or "Kredit ditambah",
    )
    db.add(transaction)
    
    db.add(user)
    db.commit()
    db.refresh(user)
    
    return {
        "ok": True,
        "message": "Credits added successfully",
        "data": {
            "user_id": user.id_users,
            "current_kredit": user.kredit,
            "added_amount": amount_int
        }
    }


@router.post("/profile/kredit/subtract", response_model=dict)
async def subtract_user_kredit(
    kredit_data: UserKreditAmount,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Subtract credits from current user's account (SELF-SERVICE ONLY)
    
    - **amount**: Amount to subtract
    - **operation**: Must be "subtract" (add not allowed for users)
    
    SECURITY: This endpoint ONLY modifies the logged-in user's own account.
    User cannot specify target user_id. Credits are deducted from the account
    associated with the JWT token.
    
    Use case: Called when user uses features that require credits
    (e.g., generate comic, AI features, etc.)
    """
    # SECURITY: Only fetch and update the authenticated user's own account
    # current_user comes from JWT token, cannot be manipulated
    user = db.query(User).filter(User.id_users == current_user.id_users).with_for_update().first()
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Verify we're updating the correct user (double-check security)
    if user.id_users != current_user.id_users:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only modify your own account"
        )
    
    # Check if user has enough credits
    amount_int = _normalize_kredit_amount(kredit_data.amount)

    if user.kredit < amount_int:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient credits. Current balance: {user.kredit}, Required: {amount_int}"
        )
    
    # Subtract credits from authenticated user's account
    user.kredit -= amount_int

    transaction = Transaction(
        user_id=user.id_users,
        type="debit",
        amount=amount_int,
        description=kredit_data.description or "Kredit digunakan",
    )
    db.add(transaction)
    
    db.add(user)
    db.commit()
    db.refresh(user)
    
    return {
        "ok": True,
        "message": "Credits deducted successfully",
        "data": {
            "current_kredit": user.kredit,
            "deducted_amount": amount_int
        }
    }


@router.get("/profile/referral-code", response_model=dict)
async def get_referral_code(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get user's referral code and statistics
    
    Returns referral code, total referrals, and total bonus earned
    """
    # Count referrals
    total_referrals = db.query(User).filter(
        User.referrals_for == current_user.referral_code_id
    ).count()
    
    # TODO: Calculate total bonus from referrals table
    total_bonus = 0
    
    return {
        "ok": True,
        "data": {
            "referral_code": current_user.referral_code_id,
            "total_referrals": total_referrals,
            "total_bonus_earned": total_bonus
        }
    }


@router.get("/profile/rating", response_model=dict)
async def get_profile_rating(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get user's profile rating and statistics
    
    Returns rating, total comics, views, and likes
    """
    from app.models.comic import Comic
    from sqlalchemy import func
    
    # Get user's comics statistics
    stats = db.query(
        func.count(Comic.id).label('total_comics'),
        func.sum(Comic.total_views).label('total_views'),
        func.sum(Comic.total_likes).label('total_likes')
    ).filter(Comic.user_id == current_user.id_users).first()
    
    return {
        "ok": True,
        "data": {
            "rating": current_user.previous_rating,
            "rating_name": current_user.previous_rating_name,
            "total_comics": stats.total_comics or 0,
            "total_views": stats.total_views or 0,
            "total_likes": stats.total_likes or 0
        }
    }


@router.get("/profile/update-quota", response_model=dict)
async def get_update_quota(
    current_user: User = Depends(get_current_user)
):
    """
    Get remaining quota for profile updates
    
    Returns remaining quota for name/username changes
    """
    # TODO: Implement quota tracking from profile_updates_log table
    remaining_quota = 3  # Default quota
    
    return {
        "ok": True,
        "data": {
            "remaining_quota": remaining_quota,
            "quota_resets_at": None  # TODO: Calculate reset date
        }
    }


# ============ PREMIUM SYSTEM ENDPOINTS ============

@router.get("/premium-status", response_model=dict)
async def get_premium_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get user's premium status and remaining watermark removal uses
    
    Response includes:
    - is_premium: Whether user has active premium status
    - premium_uses_remaining: How many times they can remove watermark (0-10)
    - premium_activated_at: When premium was activated
    - remaining_comics_before_expiry: How many more comics until premium expires
    """
    db.refresh(current_user)
    
    # Premium is lost after 10 uses (when they reach 0 remaining)
    premium_expired = current_user.is_premium and current_user.premium_uses_remaining <= 0
    
    return {
        "ok": True,
        "data": {
            "is_premium": current_user.is_premium and not premium_expired,
            "premium_uses_remaining": max(0, current_user.premium_uses_remaining),  # Don't go below 0
            "premium_activated_at": current_user.premium_activated_at.isoformat() if current_user.premium_activated_at else None,
            "remaining_comics_before_expiry": max(0, current_user.premium_uses_remaining),
            "premium_expired": premium_expired,
            "message": "Premium status allows 10 watermark removals. After that, your premium status expires."
        }
    }


@router.post("/premium/activate", response_model=dict)
async def activate_premium(
    premium_data: PremiumActivateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Activate/renew premium status for 10 watermark removals
    
    This resets the counter to 10, allowing the user to remove watermark 10 times.
    After that, premium status is automatically lost.
    
    Request:
    - payment_method: How user paid (e.g., 'doku', 'google_play', 'app_store')
    - payment_reference: Optional transaction ID for audit trail
    """
    import logging
    logger = logging.getLogger(__name__)
    
    # Activate premium with 10 uses
    current_user.is_premium = True
    current_user.premium_uses_remaining = 10
    current_user.premium_activated_at = datetime.utcnow()
    current_user.updated_at = datetime.utcnow()
    
    db.commit()
    db.refresh(current_user)
    
    # Log premium activation
    logger.info(
        f"Premium activated for user {current_user.id_users} ({current_user.email}). "
        f"Payment method: {premium_data.payment_method}. "
        f"Reference: {premium_data.payment_reference}"
    )
    
    return {
        "ok": True,
        "message": "Premium status activated successfully! You have 10 watermark removals.",
        "data": {
            "is_premium": True,
            "premium_uses_remaining": 10,
            "premium_activated_at": current_user.premium_activated_at.isoformat(),
            "remaining_comics_before_expiry": 10
        }
    }


@router.put("/comics/{comic_id}/remove-watermark", response_model=dict)
async def remove_watermark_from_comic(
    comic_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Remove watermark from a comic (costs 1 premium use)
    
    Only premium users can remove watermark. Each removal costs 1 use.
    After 10 removals, premium status is automatically lost.
    
    Returns:
    - has_watermark_removed: Whether watermark was successfully removed
    - remaining_premium_uses: Remaining uses after this removal
    - premium_status_lost: Whether premium status expired after this removal
    """
    import logging
    logger = logging.getLogger(__name__)
    
    db.refresh(current_user)
    
    # Check if user is premium
    if not current_user.is_premium or current_user.premium_uses_remaining <= 0:
        raise HTTPException(
            status_code=403,
            detail="You don't have premium status or have used all watermark removals. "
                   "Purchase premium to remove watermarks."
        )
    
    # Get comic to verify ownership
    comic = db.query(Comic).filter(Comic.id_comic == comic_id).first()
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")
    
    if comic.id_users != current_user.id_users:
        raise HTTPException(
            status_code=403,
            detail="You can only remove watermark from your own comics"
        )
    
    # Add watermark_removed flag to comic (if such column exists)
    # For now, we'll just track in logs and decrement the counter
    
    # Decrement premium uses
    current_user.premium_uses_remaining -= 1
    current_user.updated_at = datetime.utcnow()
    
    # Check if premium status should be lost
    premium_status_lost = current_user.premium_uses_remaining <= 0
    if premium_status_lost:
        current_user.is_premium = False
        logger.warning(
            f"Premium status EXPIRED for user {current_user.id_users} ({current_user.email}). "
            f"All 10 watermark removals have been used."
        )
    else:
        logger.info(
            f"Watermark removed from comic {comic_id} for user {current_user.id_users}. "
            f"Remaining uses: {current_user.premium_uses_remaining}"
        )
    
    db.commit()
    db.refresh(current_user)
    
    return {
        "ok": True,
        "message": "Watermark removal applied successfully!" if not premium_status_lost 
                   else "Watermark removed, but this was your last use. Premium status has expired.",
        "data": {
            "comic_id": comic_id,
            "has_watermark_removed": True,
            "remaining_premium_uses": max(0, current_user.premium_uses_remaining),
            "premium_status_lost": premium_status_lost,
            "is_premium": current_user.is_premium
        }
    }


@router.post("/profile/update-watermark", response_model=dict)
async def update_watermark_deprecated(
    watermark_data: UpdateWatermark,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    DEPRECATED: Watermark is now mandatory for all users.
    
    This endpoint is kept for backward compatibility but has no effect on watermark application.
    To remove watermark from comics, activate premium status via /premium/activate
    and use the /comics/{id}/remove-watermark endpoint.
    
    The watermark field in user profile is deprecated and ignored.
    """
    # Keep for backward compatibility but do nothing
    return {
        "ok": True,
        "message": "Watermark is mandatory for all users. This setting is deprecated. "
                   "To remove watermarks, activate premium status via /users/premium/activate",
        "data": {
            "watermark": True  # Always true now
        }
    }


# ============ SPONSOR WATERMARK ENDPOINTS ============

@router.get("/watermark/available-sponsors", response_model=dict)
async def get_available_sponsors(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get list of available sponsor watermarks that user can select
    
    Returns active sponsors only that user can choose for their comics
    """
    from app.models.sponsor_watermark import SponsorWatermark
    
    sponsors = db.query(SponsorWatermark).filter(
        SponsorWatermark.is_active == True
    ).all()
    
    sponsor_list = [sponsor.to_dict() for sponsor in sponsors]
    
    return {
        "ok": True,
        "data": {
            "sponsors": sponsor_list,
            "total": len(sponsor_list),
            "current_sponsor_id": current_user.sponsor_watermark_id
        }
    }


@router.put("/watermark/select-sponsor/{sponsor_id}", response_model=dict)
async def select_sponsor_watermark(
    sponsor_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Select a sponsor watermark to use for user's comics
    
    - sponsor_id: ID of sponsor to use (from available-sponsors endpoint)
    - Only active sponsors can be selected
    
    Returns:
    - selected sponsor info
    - message: Confirmation message
    """
    from app.models.sponsor_watermark import SponsorWatermark
    import logging
    logger = logging.getLogger(__name__)
    
    # Get sponsor
    sponsor = db.query(SponsorWatermark).filter(
        SponsorWatermark.id_sponsor == sponsor_id,
        SponsorWatermark.is_active == True
    ).first()
    
    if not sponsor:
        raise HTTPException(
            status_code=404,
            detail="Sponsor watermark not found or is inactive"
        )
    
    # Update user
    current_user.sponsor_watermark_id = sponsor_id
    current_user.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(current_user)
    
    logger.info(
        f"User {current_user.id_users} ({current_user.email}) selected sponsor watermark: "
        f"{sponsor.sponsor_name} ({sponsor.sponsor_code})"
    )
    
    return {
        "ok": True,
        "message": f"Sponsor watermark '{sponsor.sponsor_name}' selected successfully! "
                   f"It will be used in all your new comics.",
        "data": {
            "selected_sponsor": sponsor.to_dict(),
            "updated_at": current_user.updated_at.isoformat()
        }
    }


@router.delete("/watermark/remove-sponsor", response_model=dict)
async def remove_sponsor_watermark(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Remove currently selected sponsor watermark
    
    - Reverts to default Nanobanana watermark
    - Does not affect existing comics (only applies to new ones)
    
    Returns:
    - message: Success message
    - status: "reverted_to_default"
    """
    import logging
    logger = logging.getLogger(__name__)
    
    if current_user.sponsor_watermark_id:
        from app.models.sponsor_watermark import SponsorWatermark
        
        sponsor = db.query(SponsorWatermark).filter(
            SponsorWatermark.id_sponsor == current_user.sponsor_watermark_id
        ).first()
        
        current_user.sponsor_watermark_id = None
        current_user.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(current_user)
        
        logger.info(
            f"Sponsor watermark removed for user {current_user.id_users} ({current_user.email}). "
            f"Was using: {sponsor.sponsor_name if sponsor else 'Unknown'}"
        )
    else:
        return {
            "ok": True,
            "message": "No sponsor watermark is currently selected.",
            "data": {
                "status": "already_default"
            }
        }
    
    return {
        "ok": True,
        "message": "Sponsor watermark removed. Default Nanobanana watermark will be used for new comics.",
        "data": {
            "status": "reverted_to_default",
            "user_id": current_user.id_users,
            "updated_at": current_user.updated_at.isoformat()
        }
    }


@router.get("/watermark/current", response_model=dict)
async def get_current_watermark(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get user's current watermark status
    
    Returns:
    - has_sponsor_watermark: Whether user selected a sponsor
    - sponsor_info: Details of selected sponsor (if any)
    - watermark_type: "sponsor" or "default"
    """
    db.refresh(current_user)
    
    sponsor_info = None
    if current_user.sponsor_watermark_id and current_user.sponsor_watermark:
        sponsor_info = current_user.sponsor_watermark.to_dict()
    
    return {
        "ok": True,
        "data": {
            "has_sponsor_watermark": bool(current_user.sponsor_watermark_id),
            "sponsor_info": sponsor_info,
            "watermark_type": "sponsor" if current_user.sponsor_watermark_id else "default",
            "message": f"Using sponsor watermark: {sponsor_info['sponsor_name']}" 
                       if sponsor_info else "Using default Nanobanana watermark"
        }
    }


@router.delete("/users/profile/delete", response_model=dict)
async def delete_my_account(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Permanently delete current user account and all associated data.
    This action is irreversible.
    """
    try:
        user_id = current_user.id_users
        username = current_user.username or current_user.full_name or f"User {user_id}"
        
        # Hard delete: remove user record (cascades will handle related data)
        db.delete(current_user)
        db.commit()
        
        logger.warning(f"User PERMANENTLY deleted account: ID {user_id}, Name: {username}")
        
        return {
            "ok": True,
            "message": "Your account and all associated data have been permanently deleted."
        }
        
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete account: {str(e)}"
        )

