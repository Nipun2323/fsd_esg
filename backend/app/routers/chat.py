import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.auth import get_current_user
from app.database import get_db
from app.models import ChatTurn, Company, User
from app.schemas import ChatIn, ChatOut
from app.services.assistant import answer

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


def _company(db: Session, **where) -> Company | None:
    q = select(Company).options(selectinload(Company.rating))
    if "id" in where:
        q = q.where(Company.id == where["id"])
    else:
        q = q.where(func.lower(Company.name) == where["name"].strip().lower())
    return db.scalar(q)


@router.post("/chat", response_model=ChatOut)
def chat(
    payload: ChatIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ChatOut:
    question = next(
        (m.content for m in reversed(payload.messages) if m.role == "user"), ""
    ).strip()
    if not question:
        raise HTTPException(status_code=400, detail="No question supplied")
    if len(question) > 2000:
        raise HTTPException(status_code=400, detail="Question is too long (2,000 characters max)")

    # The selected company is the default subject. A company named in the
    # question takes over for that answer; the engine works that out.
    company: Company | None = None
    if payload.companyId:
        company = _company(db, id=payload.companyId)
    if company is None and payload.companyName:
        company = _company(db, name=payload.companyName)
    if company is None and user.company_id:
        company = _company(db, id=user.company_id)

    result = answer(db, question, company, payload.year)
    now = datetime.now(timezone.utc)

    if result["companyId"]:
        db.add(ChatTurn(company_id=result["companyId"], user_id=user.id, role="user", content=question))
        db.add(
            ChatTurn(
                company_id=result["companyId"],
                user_id=user.id,
                role="assistant",
                content=result["content"],
                citations=result["citations"],
            )
        )
        db.commit()

    return ChatOut(
        id=str(uuid.uuid4()),
        content=result["content"],
        createdAt=now.isoformat(),
        citations=result["citations"],
        companyId=result["companyId"],
        companyName=result["companyName"],
    )
