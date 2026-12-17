from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
BYTES_PER_MB = 1024 * 1024


class Settings(BaseSettings):
    """Environment-driven configuration for the Andaaz Se backend."""

    app_name: str = "Andaaz Se Backend"
    app_env: str = "development"
    api_prefix: str = "/api"
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_region: str = "ap-south-1"
    s3_bucket_name: str = ""
    s3_presigned_url_expiry_seconds: int = 300
    max_video_upload_size_mb: int = 500
    dynamodb_table_name: str = "andaaz-se-jobs"

    model_config = SettingsConfigDict(
        env_file=(".env", str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_video_upload_size_bytes(self) -> int:
        """Return the maximum allowed video upload size in bytes."""
        return self.max_video_upload_size_mb * BYTES_PER_MB


settings = Settings()
