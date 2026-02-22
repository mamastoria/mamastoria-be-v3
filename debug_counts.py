from app.core.database import SessionLocal
from app.models.comic import Comic
from sqlalchemy import or_

def check_counts():
    db = SessionLocal()
    try:
        user_id = 1
        
        # My Published
        published_query = db.query(Comic).filter(
            Comic.user_id == user_id,
            Comic.title.isnot(None),
            Comic.cover_url.isnot(None),
            Comic.is_private == False,
            Comic.deleted_at.is_(None)
        )
        print(f"Published count: {published_query.count()}")
        
        # My Private
        private_query = db.query(Comic).filter(
            Comic.user_id == user_id,
            Comic.title.isnot(None),
            Comic.cover_url.isnot(None),
            Comic.is_private == True,
            Comic.deleted_at.is_(None)
        )
        print(f"Private count: {private_query.count()}")
        
        # Drafts
        draft_query = db.query(Comic).filter(
            Comic.user_id == user_id,
            or_(Comic.title.is_(None), Comic.cover_url.is_(None)),
            Comic.deleted_at.is_(None)
        )
        print(f"Draft count: {draft_query.count()}")
        
        # Total for user
        user_total = db.query(Comic).filter(Comic.user_id == user_id).count()
        print(f"Total user comics: {user_total}")
        
    finally:
        db.close()

if __name__ == "__main__":
    check_counts()
