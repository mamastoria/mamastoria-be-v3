"""
Extended authentication endpoints: Forgot Password & Reset Password
Add these endpoints to auth.py
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models.user import User
from datetime import datetime, timedelta
import secrets
import bcrypt

router = APIRouter()


@router.post("/forgot-password", response_model=dict)
async def forgot_password(
    request_body: dict,
    db: Session = Depends(get_db)
):
    """
    Initiate forgotten password flow
    
    - **username_or_email**: Username or email of the account
    
    Returns: Instructions to check email for reset token
    """
    identifier = request_body.get("username_or_email") or request_body.get("identifier") or request_body.get("email")
    
    if not identifier:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username atau email diperlukan"
        )
    
    # Find user by username, email, or phone
    user = db.query(User).filter(
        (User.username == identifier) | 
        (User.email == identifier) | 
        (User.phone_number == identifier)
    ).first()
    
    if not user:
        # Don't reveal whether user exists (security best practice)
        return {
            "ok": True,
            "message": "Jika akun ditemukan, link reset password telah dikirim ke email"
        }
    
    # Generate reset token (valid for 1 hour)
    reset_token = secrets.token_urlsafe(32)
    user.password_reset_token = reset_token
    user.password_reset_token_expires = datetime.utcnow() + timedelta(hours=1)
    
    try:
        db.commit()
        db.refresh(user)
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal membuat token reset"
        )
    
    # In production, send email with reset link
    # Email body: "Klik link ini untuk reset password: {reset_link}"
    # reset_link = f"{FRONTEND_URL}/reset-password?token={reset_token}"
    
    return {
        "ok": True,
        "message": "Jika akun ditemukan, link reset password telah dikirim ke email",
        "debug_token": reset_token  # Remove in production
    }


@router.post("/reset-password", response_model=dict)
async def reset_password(
    reset_data: dict,
    db: Session = Depends(get_db)
):
    """
    Reset password using token
    
    - **reset_token**: Token received from forgot-password endpoint
    - **new_password**: New password (min 6 characters)
    
    Returns: Success message
    """
    reset_token = reset_data.get("reset_token")
    new_password = reset_data.get("new_password")
    
    if not reset_token or not new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token dan password baru diperlukan"
        )
    
    if len(new_password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password minimal 6 karakter"
        )
    
    # Find user with reset token
    user = db.query(User).filter(
        User.password_reset_token == reset_token
    ).first()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token tidak valid atau sudah kadaluarsa"
        )
    
    # Check if token is expired
    if user.password_reset_token_expires and user.password_reset_token_expires < datetime.utcnow():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token reset sudah kadaluarsa. Silakan request ulang."
        )
    
    # Hash new password
    password_hash = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    
    # Update user
    user.password = password_hash
    user.password_reset_token = None
    user.password_reset_token_expires = None
    
    try:
        db.commit()
        db.refresh(user)
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal reset password"
        )
    
    return {
        "ok": True,
        "message": "Password berhasil direset. Silakan login dengan password baru."
    }
