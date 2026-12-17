from fastapi import APIRouter

from app.services.health_service import get_health_status

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check() -> dict[str, str]:
    """Verify that the Andaaz Se backend API is reachable and healthy."""
    return get_health_status()
