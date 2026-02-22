"""
SponsorWatermark model - SQLAlchemy ORM
Sponsor logos that can be used as custom watermarks
"""
from sqlalchemy import Column, Integer, String, DateTime, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base


class SponsorWatermark(Base):
    """Sponsor watermark logos managed by admins"""
    
    __tablename__ = "sponsor_watermarks"
    
    # Primary Key
    id_sponsor = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    # Sponsor Info
    sponsor_name = Column(String, nullable=False, index=True)  # e.g., "Bank XYZ", "Telkom"
    sponsor_code = Column(String, unique=True, nullable=False, index=True)  # e.g., "bank_xyz"
    description = Column(String, nullable=True)  # Description/notes about sponsor
    
    # Logo
    logo_url = Column(String, nullable=False)  # URL to sponsor logo image (from GCS)
    logo_path = Column(String, nullable=False)  # Path in GCS storage
    
    # Status
    is_active = Column(Boolean, default=True, nullable=False, index=True)  # Can be used by users
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    created_by = Column(String, nullable=True)  # Admin who created it
    
    # Relationships
    users = relationship("User", back_populates="sponsor_watermark")
    
    def to_dict(self):
        return {
            "id_sponsor": self.id_sponsor,
            "sponsor_name": self.sponsor_name,
            "sponsor_code": self.sponsor_code,
            "description": self.description,
            "logo_url": self.logo_url,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
