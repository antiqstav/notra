import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import Course, Document, DocumentVersion, User
from app.schemas import CourseCreate, CourseResponse, UserProfileResponse
from app.search.cache import get_query_cache
from app.storage import PrivatePDFStorage

router = APIRouter(prefix="/api/courses", tags=["courses"])
auth_router = APIRouter(prefix="/api", tags=["auth"])


@auth_router.get("/me", response_model=UserProfileResponse)
def get_me(user: User = Depends(get_current_user)):
    return user


@router.get("", response_model=list[CourseResponse])
def list_courses(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    courses = db.scalars(
        select(Course).where(Course.user_id == user.id).order_by(Course.code.asc())
    ).all()
    return courses


@router.post("", response_model=CourseResponse, status_code=status.HTTP_201_CREATED)
def create_course(
    payload: CourseCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    course = Course(
        user_id=user.id,
        code=payload.code.strip(),
        name=payload.name.strip(),
    )
    db.add(course)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Course with code '{payload.code.strip()}' already exists.",
        )
    db.refresh(course)
    return course


@router.delete("/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_course(
    course_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    course = db.scalar(select(Course).where(Course.id == course_id, Course.user_id == user.id))
    if course is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    # Collect stored PDF paths before cascading delete
    versions = db.scalars(
        select(DocumentVersion)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Document.course_id == course.id)
    ).all()
    storage_paths = [v.storage_path for v in versions]

    db.execute(delete(Course).where(Course.id == course.id))
    db.commit()

    storage = PrivatePDFStorage()
    for p in storage_paths:
        storage.delete_file(p)
    get_query_cache().invalidate_user(user.id)
    return None
