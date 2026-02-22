"""
Commission API endpoints
List and add commissions
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from datetime import date
from typing import Optional
from decimal import Decimal

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.models.commission import Commission
from app.schemas.commission import CommissionCreate, CommissionResponse

router = APIRouter()


from app.utils.pagination import paginate, get_pagination_params
from app.utils.responses import paginated_response
from sqlalchemy.sql import func
from fastapi import Query

@router.get("/commissions", response_model=dict)
async def list_commissions(
    id_user: int,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    List commissions for a specific user

    - **id_user**: User ID (required)
    - **page**: Page number
    - **per_page**: Items per page
    - **start_date**: Filter by start date (YYYY-MM-DD)
    - **end_date**: Filter by end date (YYYY-MM-DD)
    """
    query = db.query(Commission).filter(Commission.id_user == id_user)

    if start_date:
        query = query.filter(func.date(Commission.created_at) >= start_date)
    if end_date:
        query = query.filter(func.date(Commission.created_at) <= end_date)

    # Order by created_at desc
    query = query.order_by(Commission.created_at.desc())

    # Calculate total commission for the user (before pagination)
    from sqlalchemy import func
    total_commission_query = db.query(func.sum(Commission.kredit)).filter(Commission.id_user == id_user) # Logic for total sum should ideally respect filters too, but often "Total Commission" means "Life time total".
    # However, if I filter the list, the "total_commission" usually refers to the User's balance or total earnings ever.
    # The request says "filter by created at on list commisi".
    # Usually the summary total behaves independently, but let's stick to the user Request to filter the LIST.
    # The current code calculates `total_commission` with `filter(Commission.id_user == id_user)`.
    # I will KEEP the total commission calculation UNFILTERED unless instructed otherwise, assuming it displays the "Total Earnings" card on top of the list.
    
    total_commission = total_commission_query.scalar() or Decimal("0.00")
    
    # Paginate
    page, per_page = get_pagination_params(page, per_page)
    items, total = paginate(query, page, per_page)

    data = [CommissionResponse.model_validate(commission).model_dump() for commission in items]
    
    response = paginated_response(data, page, per_page, total)
    response["total_commission"] = total_commission
    return response


@router.post("/commissions", response_model=dict)
async def add_commission(
    commission_data: CommissionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Add a new commission

    - **id_user**: User ID
    - **kredit**: Commission credit amount
    - **type**: Commission type
    - **keterangan**: Commission description
    """
    # Check if user exists
    user = db.query(User).filter(User.id_users == commission_data.id_user).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # Create commission
    new_commission = Commission(
        id_user=commission_data.id_user,
        kredit=commission_data.kredit,
        type=commission_data.type,
        keterangan=commission_data.keterangan
    )
    db.add(new_commission)

    # 2. Add to internal balance (optional, but requested in transaction)
    # user.kredit += commission_data.kredit

    # 3. Create record in transactions table
    from app.models.subscription import Transaction
    transaction = Transaction(
        user_id=commission_data.id_user,
        amount=commission_data.kredit,
        type="credit", # Commission adds to user's wealth
        description=f"Komisi: {commission_data.keterangan or commission_data.type}",
        reference_id=None # Can be updated if we have a specific source ID
    )
    db.add(transaction)

    db.commit()
    db.refresh(new_commission)

    return {
        "ok": True,
        "message": "Commission added successfully",
        "data": CommissionResponse.model_validate(new_commission).model_dump()
    }
