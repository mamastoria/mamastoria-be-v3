"""
Analytics models for tracking credit transactions and other metrics
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Numeric, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from decimal import Decimal
from app.core.database import Base


class CreditTransaction(Base):
    """Credit transaction history for analytics and auditing"""
    
    __tablename__ = "credit_transactions"
    
    # Primary Key
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    # Foreign Keys
    user_id = Column(Integer, ForeignKey('users.id_users', ondelete='CASCADE'), nullable=False, index=True)
    comic_id = Column(Integer, ForeignKey('comics.id', ondelete='SET NULL'), nullable=True, index=True)
    
    # Transaction Details
    amount = Column(Numeric(12, 2), nullable=False)  # Can be positive (credit) or negative (debit)
    type = Column(String(50), nullable=False, index=True)  # 'credit', 'debit', 'topup', 'withdraw', 'referral', etc.
    description = Column(Text, nullable=True)  # Human-readable description
    
    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    
    # Relationships
    user = relationship("User", back_populates="credit_transactions")
    comic = relationship("Comic", foreign_keys=[comic_id])
    
    def __repr__(self):
        return f"<CreditTransaction(id={self.id}, user_id={self.user_id}, amount={self.amount}, type={self.type})>"
