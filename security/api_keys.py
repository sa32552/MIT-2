import os
from fastapi import Security, HTTPException, status
from fastapi.security import APIKeyHeader

_header = APIKeyHeader(name="X-API-Key", auto_error=False)

# En production, stocker dans une DB ou un secret manager
_VALID_KEYS = set(filter(None, os.getenv("API_KEYS", "dev-key-123").split(",")))


async def require_api_key(key: str = Security(_header)) -> str:
    if not key or key not in _VALID_KEYS:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing API key")
    return key
