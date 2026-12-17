def get_health_status() -> dict[str, str]:
    """Return the current health payload for the backend service."""
    return {
        "status": "ok",
        "message": "Andaaz Se backend is running",
    }
