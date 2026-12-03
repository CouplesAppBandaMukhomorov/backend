from fastapi import APIRouter

from app.api.v1 import (
    activity, auth, calendar, couples, google_auth, invitations, notes, notifications, search, users, wishlists,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(couples.router)
api_router.include_router(invitations.router)
api_router.include_router(google_auth.router)
api_router.include_router(calendar.router)
api_router.include_router(notes.router)
api_router.include_router(wishlists.router)
api_router.include_router(notifications.router)
api_router.include_router(activity.router)
api_router.include_router(search.router)
