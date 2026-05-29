from datetime import timedelta, timezone, datetime

import redis.asyncio as redis
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis_keys import blacklist_key, refresh_key
from app.core.security import (
    DUMMY_HASH,
    create_access_token,
    create_refresh_token,
    decode_access_token,
    decode_refresh_token,
    hash_password,
    verify_password,
)
from app.config import settings
from app.models.user import User
from app.repositories.user_repo import UserRepository
from app.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    UpdateProfileRequest,
    UserOut,
)


class AuthService:
    def __init__(self, db: AsyncSession, redis_client: redis.Redis) -> None:
        self._db = db
        self._redis = redis_client
        self._repo = UserRepository(db)

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _issue_tokens(self, user: User) -> AuthResponse:
        access_token, _ = create_access_token(user.id)
        refresh_token, refresh_jti = create_refresh_token(user.id)
        ttl = int(timedelta(days=settings.JWT_REFRESH_EXPIRE_DAYS).total_seconds())
        await self._redis.setex(refresh_key(refresh_jti), ttl, user.id)
        return AuthResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            user=UserOut.model_validate(user),
        )

    # ── Public API ────────────────────────────────────────────────────────────

    async def register(self, body: RegisterRequest) -> AuthResponse:
        if await self._repo.email_exists(body.email):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )
        user = await self._repo.create(
            email=body.email.lower(),
            name=body.name.strip(),
            password_hash=hash_password(body.password),
        )
        return await self._issue_tokens(user)

    async def login(self, body: LoginRequest) -> AuthResponse:
        user = await self._repo.get_by_email(body.email)
        # Always run bcrypt to prevent timing-based email enumeration
        candidate_hash = user.password_hash if user else DUMMY_HASH
        if not verify_password(body.password, candidate_hash) or user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )
        return await self._issue_tokens(user)

    async def refresh(self, refresh_token: str) -> AuthResponse:
        from jose import JWTError
        exc = HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )
        try:
            payload = decode_refresh_token(refresh_token)
            jti: str = payload["jti"]
            user_id: str = payload["sub"]
        except (JWTError, KeyError):
            raise exc

        stored = await self._redis.get(refresh_key(jti))
        if not stored:
            raise exc

        # Rotate: revoke old refresh token, issue new pair
        await self._redis.delete(refresh_key(jti))

        user = await self._repo.get(user_id)
        if user is None:
            raise exc

        return await self._issue_tokens(user)

    async def logout(self, access_token: str, refresh_token: str | None) -> None:
        from jose import JWTError
        try:
            payload = decode_access_token(access_token)
            jti = payload["jti"]
            exp = payload["exp"]
            ttl = max(1, int(exp - datetime.now(timezone.utc).timestamp()))
            await self._redis.setex(blacklist_key(jti), ttl, "1")
        except (JWTError, KeyError):
            pass  # already expired — nothing to blacklist

        if refresh_token:
            try:
                rp = decode_refresh_token(refresh_token)
                await self._redis.delete(refresh_key(rp["jti"]))
            except Exception:
                pass

    async def update_profile(self, user: User, body: UpdateProfileRequest) -> UserOut:
        if body.name is not None:
            user.name = body.name
        return UserOut.model_validate(user)

    async def change_password(self, user: User, body: ChangePasswordRequest) -> None:
        if not verify_password(body.current_password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is incorrect",
            )
        user.password_hash = hash_password(body.new_password)
