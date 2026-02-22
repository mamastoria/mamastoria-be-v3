"""
Comic model - SQLAlchemy ORM
Converted from Laravel Comic model
"""
from sqlalchemy import Column, Integer, String, Text, DateTime, BigInteger, ForeignKey, JSON, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base


class Comic(Base):
    """Comic model for comic content and metadata"""
    
    __tablename__ = "comics"
    
    # Primary Key
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    # Foreign Key
    user_id = Column(Integer, ForeignKey('users.id_users', ondelete='CASCADE'), nullable=False, index=True)
    
    # Stage 1: Story Idea Data
    story_idea = Column(Text, nullable=True)
    summary = Column(Text, nullable=True)
    theme = Column(String, nullable=True)
    keywords = Column(JSON, nullable=True)  # Array of keywords
    
    # Stage 2: Style Data
    style = Column(String, nullable=True)
    mood = Column(String, nullable=True)
    page_count = Column(Integer, nullable=True)
    
    # Stage 3: Character & Background Selection
    selected_character_key = Column(String, nullable=True)
    selected_backgrounds = Column(JSON, nullable=True)  # Array of background IDs
    
    # Final Stage: Publish Data
    title = Column(String, nullable=True, index=True)
    publisher = Column(String, nullable=True, index=True)
    genre = Column(JSON, nullable=True)  # Array of genres
    synopsis = Column(Text, nullable=True)
    tags = Column(String, nullable=True, index=True)  # e.g., "#sultanagung #kerajaan"
    
    # URLs (after render/publish)
    cover_url = Column(String, nullable=True)
    preview_video_url = Column(String, nullable=True)
    subtitle_url = Column(String, nullable=True)
    subtitles = Column(JSON, nullable=True) # Map of lang -> url
    pdf_url = Column(String, nullable=True)
    narration_audio_url = Column(String, nullable=True)
    videos = Column(JSON, nullable=True, server_default='{}')  # Map of lang -> video_url (e.g., {"en": "url", "id": "url"})
    
    # Draft generation job tracking
    draft_job_id = Column(String, nullable=True)
    draft_job_status = Column(String, nullable=True, index=True)
    
    # Publish Status
    status = Column(Boolean, default=False, nullable=True) # Default false as requested
    is_private = Column(Boolean, default=False, nullable=False, server_default='0')  # Private/Public toggle
    
    # Generation Timing (for performance monitoring)
    script_started_at = Column(DateTime(timezone=True), nullable=True)
    script_completed_at = Column(DateTime(timezone=True), nullable=True)
    render_started_at = Column(DateTime(timezone=True), nullable=True)
    render_completed_at = Column(DateTime(timezone=True), nullable=True)
    clipping_started_at = Column(DateTime(timezone=True), nullable=True)
    clipping_completed_at = Column(DateTime(timezone=True), nullable=True)
    video_started_at = Column(DateTime(timezone=True), nullable=True)
    video_completed_at = Column(DateTime(timezone=True), nullable=True)
    
    # Job Queue Retry Tracking
    script_retry_count = Column(Integer, default=0, nullable=False, server_default='0')
    image_retry_count = Column(Integer, default=0, nullable=False, server_default='0')
    video_retry_count = Column(Integer, default=0, nullable=False, server_default='0')
    last_error_message = Column(Text, nullable=True)
    last_error_at = Column(DateTime(timezone=True), nullable=True)
    
    # Job Locking (prevent race conditions)
    locked_by = Column(String(100), nullable=True)
    locked_at = Column(DateTime(timezone=True), nullable=True)
    
    # Layout
    layout = Column(String, nullable=True)  # e.g., "portrait", "landscape"
    
    # Language Selection (for TTS narrator)
    language = Column(String(10), default='id', nullable=False, server_default='id')  # 'en' or 'id'
    
    # Statistics
    total_views = Column(BigInteger, default=0, nullable=False)
    total_likes = Column(BigInteger, default=0, nullable=False)
    total_comments = Column(BigInteger, default=0, nullable=False)
    total_shares = Column(BigInteger, default=0, nullable=False)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    deleted_at = Column(DateTime(timezone=True), nullable=True)  # Soft delete: NULL = not deleted
    
    # Relationships
    user = relationship("User", back_populates="comics")
    panels = relationship("ComicPanel", back_populates="comic", cascade="all, delete-orphan", order_by="ComicPanel.page_number, ComicPanel.panel_number")
    comments = relationship("Comment", back_populates="comic", cascade="all, delete-orphan")
    panel_ideas = relationship("ComicPanelIdea", back_populates="comic", cascade="all, delete-orphan")
    regenerate_history = relationship("ComicRegenerateHistory", back_populates="comic", cascade="all, delete-orphan")
    
    # Many-to-Many relationships
    liked_by_users = relationship(
        "User",
        secondary="comic_user",
        back_populates="liked_comics"
    )
    
    viewed_by_users = relationship(
        "User",
        secondary="comic_views",
        back_populates="read_comics"
    )
    
    banners = relationship(
        "Banner",
        secondary="banner_comic",
        back_populates="comics"
    )
    
    def __repr__(self):
        return f"<Comic(id={self.id}, title={self.title}, user_id={self.user_id})>"
    
    # Valid status transitions (prevent invalid state changes that cause deadlocks)
    # TODO: Re-enable @validates decorator after all comics in DB have valid states
    VALID_STATUS_TRANSITIONS = {
        None: ['PENDING', 'GENERATING_SCRIPT'],           # New comic
        'PENDING': ['GENERATING_SCRIPT', 'FAILED'],       # Generate script
        'GENERATING_SCRIPT': ['SCRIPT_READY', 'FAILED'],  # Script done or failed
        'SCRIPT_READY': ['RENDERING', 'PENDING', 'FAILED'],  # Start rendering or retry from admin
        'RENDERING': ['PROCESSING', 'SCRIPT_READY', 'FAILED'],  # Images done, images failed, or critical error
        'PROCESSING': ['COMPLETED', 'FAILED'],            # Video done or failed
        'COMPLETED': ['FAILED'],                          # Mark as failed if reprocessing needed
        'FAILED': ['PENDING', 'GENERATING_SCRIPT'],       # Retry from admin
    }
    
    @property
    def is_published(self) -> bool:
        """Check if comic is published (has title and cover)"""
        return bool(self.title and self.cover_url)
    
    @property
    def is_draft(self) -> bool:
        """Check if comic is still in draft"""
        return not self.is_published


# Pivot table for Comic-User likes (Many-to-Many)
class ComicUser(Base):
    """Pivot table for comic likes"""
    
    __tablename__ = "comic_user"
    
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    comic_id = Column(Integer, ForeignKey('comics.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey('users.id_users', ondelete='CASCADE'), nullable=False, index=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


# Pivot table for Comic Views (Read History)
class ComicView(Base):
    """Pivot table for comic read history"""
    
    __tablename__ = "comic_views"
    
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    comic_id = Column(Integer, ForeignKey('comics.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey('users.id_users', ondelete='CASCADE'), nullable=False, index=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


# Pivot table for Comic Shares
class ComicShare(Base):
    """Pivot table for comic shares"""
    
    __tablename__ = "comic_share"
    
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    comic_id = Column(Integer, ForeignKey('comics.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey('users.id_users', ondelete='CASCADE'), nullable=False, index=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


# Comic Regenerate History - Tracks all video regeneration attempts
class ComicRegenerateHistory(Base):
    """Tracks all attempts to regenerate comic videos with different narrator languages"""
    
    __tablename__ = "comic_regenerate_history"
    
    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    
    # Foreign Keys
    comic_id = Column(Integer, ForeignKey('comics.id', ondelete='CASCADE'), nullable=False, index=True)
    triggered_by = Column(Integer, ForeignKey('users.id_users', ondelete='SET NULL'), nullable=True, index=True)
    
    # Language tracking
    old_language = Column(String(10), nullable=True)  # Previous language ('en' or 'id')
    new_language = Column(String(10), nullable=False)  # Target language ('en' or 'id')
    
    # Status tracking
    status = Column(String(50), default='QUEUED', nullable=False, index=True)
    # Status values: QUEUED, PROCESSING, COMPLETED, FAILED
    
    # Cloud Tasks tracking
    task_id = Column(String(500), nullable=True, index=True)
    
    # Timing
    triggered_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    video_started_at = Column(DateTime(timezone=True), nullable=True)
    video_completed_at = Column(DateTime(timezone=True), nullable=True)
    
    # Retry tracking
    retry_count = Column(Integer, default=0, nullable=False, server_default='0')
    
    # Result tracking
    success = Column(Boolean, nullable=True)  # True if completed successfully, False if failed, NULL if still processing
    error_message = Column(Text, nullable=True)
    error_at = Column(DateTime(timezone=True), nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    
    # Relationships
    comic = relationship("Comic", back_populates="regenerate_history")
    triggered_by_user = relationship("User", foreign_keys=[triggered_by], back_populates="regenerate_history")
    
    @property
    def duration_seconds(self) -> int:
        """Calculate duration of video generation if completed"""
        if self.video_started_at and self.video_completed_at:
            delta = self.video_completed_at - self.video_started_at
            return int(delta.total_seconds())
        return 0
    
    @property
    def is_processing(self) -> bool:
        """Check if regeneration is still processing"""
        return self.status in ['QUEUED', 'PROCESSING']
    
    @property
    def is_completed(self) -> bool:
        """Check if regeneration is completed"""
        return self.status == 'COMPLETED'
    
    @property
    def is_failed(self) -> bool:
        """Check if regeneration failed"""
        return self.status == 'FAILED'
    
    def __repr__(self):
        return f"<ComicRegenerateHistory(id={self.id}, comic_id={self.comic_id}, status={self.status})>"



