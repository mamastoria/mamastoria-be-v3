"""
Models package - Import all models here for easy access

IMPORTANT: Order matters for SQLAlchemy mapper resolution.
Models with no ForeignKey dependencies must be imported first,
then models that depend on them.
"""

# 1. Independent models first (no FK to other app models)
from app.models.sponsor_watermark import SponsorWatermark
from app.models.master_data import Style, Genre, Character, Background, AssetMusic
from app.models.config_app import Config

# 2. User (depends on SponsorWatermark FK)
from app.models.user import User

# 3. Comic (depends on User)
from app.models.comic import Comic, ComicUser, ComicView, ComicShare, ComicRegenerateHistory
from app.models.comic_panel import ComicPanel, ComicPanelIdea

# 4. Models that depend on User and/or Comic
from app.models.analytics import CreditTransaction
from app.models.comment import Comment
from app.models.subscription import SubscriptionPackage, Subscription, PaymentTransaction, Transaction
from app.models.notification import Notification, Banner, BannerComic
from app.models.comic_request import ComicRequest
from app.models.follow import Follow
from app.models.referral import Referral
from app.models.commission import Commission
from app.models.withdrawal import Withdrawal


__all__ = [
    # Sponsor
    "SponsorWatermark",

    # User
    "User",

    # Comic
    "Comic",
    "ComicUser",
    "ComicView",
    "ComicShare",
    "ComicRegenerateHistory",
    "ComicPanel",
    "ComicPanelIdea",

    # Analytics
    "CreditTransaction",

    # Social
    "Comment",
    "Follow",

    # Master Data
    "Style",
    "Genre",
    "Character",
    "Background",
    "AssetMusic",

    # Subscription & Payment
    "SubscriptionPackage",
    "Subscription",
    "PaymentTransaction",
    "Transaction",

    # Notification & Banner
    "Notification",
    "Banner",
    "BannerComic",

    # Request
    "ComicRequest",

    # Referral, Commission & Withdrawal
    "Referral",
    "Commission",
    "Withdrawal",
]
