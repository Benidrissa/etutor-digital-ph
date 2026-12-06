"""Local authentication service with TOTP MFA."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from structlog import get_logger

from app.domain.models.auth import MagicLink, PasswordResetToken, RefreshToken, TOTPSecret
from app.domain.models.user import User, UserRole
from app.domain.services.email_otp_service import EmailOTPService
from app.domain.services.email_service import EmailService
from app.domain.services.jwt_auth_service import JWTAuthService
from app.domain.services.password_service import PasswordService
from app.domain.services.phone_otp_service import PhoneOTPError, PhoneOTPService, normalize_phone
from app.domain.services.platform_settings_service import SettingsCache
from app.domain.services.totp_service import TOTPService
from app.infrastructure.config.settings import settings

logger = get_logger(__name__)


def _lock_remaining_minutes(locked_until: datetime | None) -> int | None:
    """Minutes left on a brute-force lock, or None when it isn't active.

    The lock columns are ``timestamp with time zone``, so the database returns
    aware datetimes; comparing them with naive ``datetime.utcnow()`` raised a
    TypeError on every attempt once a lock was set, which made the lock
    permanent (#2804). A naive value is read as UTC.
    """
    if locked_until is None:
        return None
    if locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=UTC)
    remaining = (locked_until - datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        return None
    return max(1, int(remaining // 60))


class AuthenticationError(Exception):
    """Authentication related errors."""

    pass


class LocalAuthService:
    """Local authentication service with TOTP MFA support."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.jwt_service = JWTAuthService()
        self.totp_service = TOTPService()
        self.email_service = EmailService()
        self.email_otp_service = EmailOTPService(db)
        self.phone_otp_service = PhoneOTPService(db)
        self.password_service = PasswordService()

    async def register_user(
        self,
        email: str,
        name: str,
        preferred_language: str = "fr",
        country: str | None = None,
        professional_role: str | None = None,
    ) -> dict[str, Any]:
        """Register a new user and setup TOTP.

        Args:
            email: User email
            name: User full name
            preferred_language: User preferred language (fr/en)
            country: User's country (ECOWAS code)
            professional_role: Professional role

        Returns:
            Dict with user info, QR code, and backup codes

        Raises:
            AuthenticationError: If user already exists
        """
        try:
            # Check if user already exists
            existing_user = await self.db.scalar(select(User).where(User.email == email))
            if existing_user:
                raise AuthenticationError("User already exists")

            # Assign admin role if email matches ADMIN_EMAIL setting
            initial_role = (
                UserRole.admin
                if settings.admin_email and email.lower() == settings.admin_email.lower()
                else UserRole.user
            )

            # Create user
            user = User(
                id=uuid4(),
                email=email,
                name=name,
                preferred_language=preferred_language,
                country=country,
                professional_role=professional_role,
                current_level=1,  # Will be set after placement test
                streak_days=0,
                role=initial_role,
                last_active=datetime.utcnow(),
                created_at=datetime.utcnow(),
            )
            self.db.add(user)

            # Generate TOTP secret
            totp_secret = self.totp_service.generate_secret()
            backup_codes = self.totp_service.generate_backup_codes()

            # Create TOTP record
            totp_record = TOTPSecret(
                id=uuid4(),
                user_id=user.id,
                secret=totp_secret,
                backup_codes=self.totp_service.hash_backup_codes(backup_codes),
                is_verified=False,
                created_at=datetime.utcnow(),
            )
            self.db.add(totp_record)

            # Generate QR code
            qr_code = self.totp_service.generate_qr_code(totp_secret, email)

            await self.db.commit()

            # Auto-provision subscription for admin users
            if initial_role == UserRole.admin:
                from app.domain.services.subscription_service import SubscriptionService

                await SubscriptionService().ensure_admin_subscription(user.id, self.db)

            logger.info("User registered successfully", user_id=str(user.id), email=email)

            return {
                "user_id": str(user.id),
                "email": email,
                "name": name,
                "qr_code": qr_code,
                "backup_codes": backup_codes,
                "secret": totp_secret,  # For manual entry
                "provisioning_uri": self.totp_service.get_provisioning_uri(totp_secret, email),
            }

        except Exception as e:
            await self.db.rollback()
            logger.error("Registration failed", email=email, error=str(e))
            if isinstance(e, AuthenticationError):
                raise
            raise AuthenticationError(f"Registration failed: {e}")

    async def verify_totp_setup(self, user_id: str, totp_code: str) -> dict[str, Any]:
        """Verify TOTP setup and complete registration.

        Args:
            user_id: User UUID
            totp_code: 6-digit TOTP code from authenticator

        Returns:
            Dict with access token and user info

        Raises:
            AuthenticationError: If verification fails
        """
        try:
            # Get user and TOTP secret
            user = await self.db.scalar(select(User).where(User.id == UUID(user_id)))
            if not user:
                raise AuthenticationError("User not found")

            totp_record = await self.db.scalar(
                select(TOTPSecret).where(
                    and_(TOTPSecret.user_id == UUID(user_id), TOTPSecret.is_verified == False)
                )
            )
            if not totp_record:
                raise AuthenticationError("TOTP setup not found or already verified")

            # Verify TOTP code
            is_valid = self.totp_service.verify_token(totp_record.secret, totp_code)
            if not is_valid:
                raise AuthenticationError("Invalid TOTP code")

            # Mark as verified
            totp_record.is_verified = True
            totp_record.verified_at = datetime.utcnow()

            # Create tokens
            access_token = self.jwt_service.create_access_token(
                user_id=str(user.id),
                email=user.email,
                phone_number=user.phone_number,
                preferred_language=user.preferred_language,
                country=user.country,
                current_level=user.current_level,
                role=user.role.value,
            )

            refresh_token = self.jwt_service.create_refresh_token()
            refresh_record = RefreshToken(
                id=uuid4(),
                user_id=user.id,
                token_hash=self.jwt_service.hash_token(refresh_token),
                expires_at=self.jwt_service.get_token_expiry("refresh"),
                created_at=datetime.utcnow(),
            )
            self.db.add(refresh_record)

            await self.db.commit()

            # Send welcome email
            await self.email_service.send_welcome_email(
                user.email, user.name, user.preferred_language
            )

            # Kick off background prefetch of first 2 lessons for new user
            try:
                from app.tasks.content_generation import prefetch_next_lessons_task

                prefetch_next_lessons_task.delay(
                    user_id=str(user.id),
                    module_id="",
                    current_unit_id="",
                    language=user.preferred_language,
                    country=user.country or "CI",
                    level=user.current_level or 1,
                    module_number=1,
                )
            except Exception as prefetch_exc:
                logger.warning(
                    "Failed to dispatch prefetch task on registration",
                    user_id=str(user.id),
                    error=str(prefetch_exc),
                )

            logger.info("TOTP setup verified", user_id=user_id, email=user.email)

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
                "user": {
                    "id": str(user.id),
                    "email": user.email,
                    "name": user.name,
                    "preferred_language": user.preferred_language,
                    "country": user.country,
                    "current_level": user.current_level,
                    "role": user.role,
                },
            }

        except Exception as e:
            await self.db.rollback()
            logger.error("TOTP verification failed", user_id=user_id, error=str(e))
            if isinstance(e, AuthenticationError):
                raise
            raise AuthenticationError(f"Verification failed: {e}")

    async def login_with_totp(self, email: str, totp_code: str) -> dict[str, Any]:
        """Login with email and TOTP code.

        Args:
            email: User email
            totp_code: 6-digit TOTP code from authenticator

        Returns:
            Dict with access token and user info

        Raises:
            AuthenticationError: If login fails
        """
        try:
            # Get user
            user = await self.db.scalar(select(User).where(User.email == email))
            if not user:
                raise AuthenticationError("Invalid credentials")

            # Get TOTP secret
            totp_record = await self.db.scalar(
                select(TOTPSecret).where(
                    and_(TOTPSecret.user_id == user.id, TOTPSecret.is_verified == True)
                )
            )
            if not totp_record:
                raise AuthenticationError("MFA not set up for this account")

            _cache = SettingsCache.instance()
            _MAX_FAILED = _cache.get("auth-max-failed-totp-attempts", 10)
            _LOCKOUT_MINUTES = _cache.get("auth-totp-lockout-minutes", 15)

            # Check account lockout
            remaining = _lock_remaining_minutes(totp_record.locked_until)
            if remaining is not None:
                raise AuthenticationError(
                    f"Account temporarily locked due to too many failed attempts. "
                    f"Try again in {remaining} minute(s)."
                )

            # Try backup code first, then TOTP
            is_valid = False
            if len(totp_code) == 8:  # Backup code
                is_valid, updated_codes = self.totp_service.verify_backup_code(
                    totp_record.backup_codes or "[]", totp_code
                )
                if is_valid:
                    totp_record.backup_codes = updated_codes
            else:  # Regular TOTP
                is_valid = self.totp_service.verify_token(totp_record.secret, totp_code)

            if not is_valid:
                totp_record.failed_attempts = (totp_record.failed_attempts or 0) + 1
                if totp_record.failed_attempts >= _MAX_FAILED:
                    totp_record.locked_until = datetime.now(UTC) + timedelta(
                        minutes=_LOCKOUT_MINUTES
                    )
                    totp_record.failed_attempts = 0
                    await self.db.commit()
                    raise AuthenticationError(
                        f"Account locked for {_LOCKOUT_MINUTES} minutes after too many failed attempts."
                    )
                await self.db.commit()
                raise AuthenticationError("Invalid authentication code")

            # Reset failure counter on success
            totp_record.failed_attempts = 0
            totp_record.locked_until = None

            # Update user activity
            user.last_active = datetime.utcnow()

            # Create tokens
            access_token = self.jwt_service.create_access_token(
                user_id=str(user.id),
                email=user.email,
                phone_number=user.phone_number,
                preferred_language=user.preferred_language,
                country=user.country,
                current_level=user.current_level,
                role=user.role.value,
            )

            refresh_token = self.jwt_service.create_refresh_token()
            refresh_record = RefreshToken(
                id=uuid4(),
                user_id=user.id,
                token_hash=self.jwt_service.hash_token(refresh_token),
                expires_at=self.jwt_service.get_token_expiry("refresh"),
                created_at=datetime.utcnow(),
                last_used_at=datetime.utcnow(),
            )
            self.db.add(refresh_record)

            await self.db.commit()

            logger.info("User logged in successfully", user_id=str(user.id), email=email)

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
                "user": {
                    "id": str(user.id),
                    "email": user.email,
                    "name": user.name,
                    "preferred_language": user.preferred_language,
                    "country": user.country,
                    "current_level": user.current_level,
                    "role": user.role,
                },
            }

        except Exception as e:
            await self.db.rollback()
            logger.error("Login failed", email=email, error=str(e))
            if isinstance(e, AuthenticationError):
                raise
            raise AuthenticationError(f"Login failed: {e}")

    async def send_magic_link(self, email: str) -> bool:
        """Send magic link for account recovery.

        Args:
            email: User email

        Returns:
            True if magic link was sent

        Raises:
            AuthenticationError: If user not found
        """
        try:
            # Get user
            user = await self.db.scalar(select(User).where(User.email == email))
            if not user:
                # Don't reveal if email exists or not
                logger.warning("Magic link requested for non-existent email", email=email)
                return True

            # Generate magic link token
            magic_token = self.jwt_service.generate_magic_link_token()

            # Store magic link
            magic_link = MagicLink(
                id=uuid4(),
                user_id=user.id,
                token_hash=self.jwt_service.hash_token(magic_token),
                expires_at=datetime.utcnow() + timedelta(hours=1),
                created_at=datetime.utcnow(),
            )
            self.db.add(magic_link)

            # Clean up old magic links for this user
            await self.db.execute(
                delete(MagicLink).where(
                    and_(MagicLink.user_id == user.id, MagicLink.expires_at < datetime.utcnow())
                )
            )

            await self.db.commit()

            # Send email
            success = await self.email_service.send_magic_link(
                email, magic_token, user.preferred_language
            )

            logger.info("Magic link sent", email=email, success=success)
            return success

        except Exception as e:
            await self.db.rollback()
            logger.error("Failed to send magic link", email=email, error=str(e))
            raise AuthenticationError("Failed to send recovery email")

    async def verify_magic_link(self, token: str) -> dict[str, Any]:
        """Verify magic link and allow user to reset MFA.

        Args:
            token: Magic link token

        Returns:
            Temporary access token for MFA setup

        Raises:
            AuthenticationError: If token is invalid
        """
        try:
            # Find magic link
            token_hash = self.jwt_service.hash_token(token)
            magic_link = await self.db.scalar(
                select(MagicLink).where(
                    and_(
                        MagicLink.token_hash == token_hash,
                        MagicLink.expires_at > datetime.utcnow(),
                        MagicLink.used_at.is_(None),
                    )
                )
            )

            if not magic_link:
                raise AuthenticationError("Invalid or expired magic link")

            # Get user
            user = await self.db.scalar(select(User).where(User.id == magic_link.user_id))
            if not user:
                raise AuthenticationError("User not found")

            # Mark magic link as used
            magic_link.used_at = datetime.utcnow()

            # Remove existing TOTP setup
            await self.db.execute(delete(TOTPSecret).where(TOTPSecret.user_id == user.id))

            # Generate new TOTP setup
            totp_secret = self.totp_service.generate_secret()
            backup_codes = self.totp_service.generate_backup_codes()

            totp_record = TOTPSecret(
                id=uuid4(),
                user_id=user.id,
                secret=totp_secret,
                backup_codes=self.totp_service.hash_backup_codes(backup_codes),
                is_verified=False,
                created_at=datetime.utcnow(),
            )
            self.db.add(totp_record)

            # Generate QR code
            qr_code = self.totp_service.generate_qr_code(totp_secret, user.email)

            await self.db.commit()

            logger.info("Magic link verified, MFA reset", user_id=str(user.id), email=user.email)

            return {
                "user_id": str(user.id),
                "email": user.email,
                "name": user.name,
                "qr_code": qr_code,
                "backup_codes": backup_codes,
                "secret": totp_secret,
                "provisioning_uri": self.totp_service.get_provisioning_uri(totp_secret, user.email),
            }

        except Exception as e:
            await self.db.rollback()
            logger.error("Magic link verification failed", error=str(e))
            if isinstance(e, AuthenticationError):
                raise
            raise AuthenticationError("Magic link verification failed")

    async def refresh_access_token(self, refresh_token: str) -> dict[str, Any]:
        """Refresh access token using refresh token.

        Args:
            refresh_token: Refresh token

        Returns:
            New access token

        Raises:
            AuthenticationError: If refresh token is invalid
        """
        try:
            token_hash = self.jwt_service.hash_token(refresh_token)

            # Find refresh token
            refresh_record = await self.db.scalar(
                select(RefreshToken).where(
                    and_(
                        RefreshToken.token_hash == token_hash,
                        RefreshToken.expires_at > datetime.utcnow(),
                    )
                )
            )

            if not refresh_record:
                raise AuthenticationError("Invalid or expired refresh token")

            # Get user
            user = await self.db.scalar(select(User).where(User.id == refresh_record.user_id))
            if not user:
                raise AuthenticationError("User not found")

            # Update refresh token usage
            refresh_record.last_used_at = datetime.utcnow()
            user.last_active = datetime.utcnow()

            # Create new access token
            access_token = self.jwt_service.create_access_token(
                user_id=str(user.id),
                email=user.email,
                phone_number=user.phone_number,
                preferred_language=user.preferred_language,
                country=user.country,
                current_level=user.current_level,
                role=user.role.value,
            )

            await self.db.commit()

            logger.info("Access token refreshed", user_id=str(user.id))

            return {
                "access_token": access_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
            }

        except Exception as e:
            await self.db.rollback()
            logger.error("Token refresh failed", error=str(e))
            if isinstance(e, AuthenticationError):
                raise
            raise AuthenticationError("Token refresh failed")

    async def logout(self, refresh_token: str) -> bool:
        """Logout user by invalidating refresh token.

        Args:
            refresh_token: Refresh token to invalidate

        Returns:
            True if logout successful
        """
        try:
            token_hash = self.jwt_service.hash_token(refresh_token)

            # Delete refresh token
            await self.db.execute(delete(RefreshToken).where(RefreshToken.token_hash == token_hash))

            await self.db.commit()

            logger.info("User logged out")
            return True

        except Exception as e:
            await self.db.rollback()
            logger.error("Logout failed", error=str(e))
            return False

    async def register_user_with_email_otp(
        self,
        email: str,
        name: str,
        preferred_language: str = "fr",
        country: str | None = None,
        professional_role: str | None = None,
        ip_address: str | None = None,
    ) -> dict[str, Any]:
        """Register a new user and send email OTP for verification.

        Args:
            email: User email
            name: User full name
            preferred_language: User preferred language (fr/en)
            country: User's country (ECOWAS code)
            professional_role: Professional role
            ip_address: Client IP address for rate limiting

        Returns:
            Dict with user info and OTP details

        Raises:
            AuthenticationError: If user already exists or OTP sending fails
        """
        try:
            # Check if user already exists
            existing_user = await self.db.scalar(select(User).where(User.email == email))
            if existing_user:
                raise AuthenticationError("User already exists")

            # Assign admin role if email matches ADMIN_EMAIL setting
            initial_role = (
                UserRole.admin
                if settings.admin_email and email.lower() == settings.admin_email.lower()
                else UserRole.user
            )

            # Create user (without TOTP setup)
            user = User(
                id=uuid4(),
                email=email,
                name=name,
                preferred_language=preferred_language,
                country=country,
                professional_role=professional_role,
                current_level=1,  # Will be set after placement test
                streak_days=0,
                role=initial_role,
                last_active=datetime.utcnow(),
                created_at=datetime.utcnow(),
            )
            self.db.add(user)
            await self.db.commit()

            # Auto-provision subscription for admin users
            if initial_role == UserRole.admin:
                from app.domain.services.subscription_service import SubscriptionService

                await SubscriptionService().ensure_admin_subscription(user.id, self.db)

            # Send email OTP
            otp_result = await self.email_otp_service.send_registration_otp(
                email, user.id, preferred_language, ip_address
            )

            logger.info(
                "User registration with email OTP initiated", user_id=str(user.id), email=email
            )

            return {
                "user_id": str(user.id),
                "email": email,
                "name": name,
                "verification_method": "email_otp",
                "otp_id": otp_result["otp_id"],
                "expires_at": otp_result["expires_at"],
                "expires_in_seconds": otp_result["expires_in_seconds"],
            }

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Email OTP registration failed", email=email, error=str(e))
            raise AuthenticationError(f"Registration failed: {e}")

    async def verify_email_otp_registration(
        self, otp_id: str, otp_code: str, ip_address: str | None = None
    ) -> dict[str, Any]:
        """Verify email OTP and complete registration.

        Args:
            otp_id: OTP record ID
            otp_code: 6-digit OTP code
            ip_address: Client IP address

        Returns:
            Dict with access token and user info

        Raises:
            AuthenticationError: If verification fails
        """
        try:
            # Verify OTP
            otp_result = await self.email_otp_service.verify_otp(otp_id, otp_code, ip_address)

            if not otp_result["verified"] or otp_result["purpose"] != "registration":
                raise AuthenticationError("Invalid OTP verification")

            # Get user
            user = otp_result.get("user")
            if not user:
                raise AuthenticationError("User not found after OTP verification")

            user_obj = await self.db.scalar(select(User).where(User.id == UUID(user["id"])))
            if not user_obj:
                raise AuthenticationError("User not found")

            # Create tokens
            access_token = self.jwt_service.create_access_token(
                user_id=user["id"],
                email=user["email"],
                phone_number=user.get("phone_number"),
                preferred_language=user["preferred_language"],
                country=user["country"],
                current_level=user["current_level"],
                role=user_obj.role.value,
            )

            refresh_token = self.jwt_service.create_refresh_token()
            refresh_record = RefreshToken(
                id=uuid4(),
                user_id=user_obj.id,
                token_hash=self.jwt_service.hash_token(refresh_token),
                expires_at=self.jwt_service.get_token_expiry("refresh"),
                created_at=datetime.utcnow(),
            )
            self.db.add(refresh_record)

            await self.db.commit()

            # Send welcome email
            await self.email_service.send_welcome_email(
                user["email"], user["name"], user["preferred_language"]
            )

            # Kick off background prefetch of first 2 lessons for new user
            try:
                from app.tasks.content_generation import prefetch_next_lessons_task

                prefetch_next_lessons_task.delay(
                    user_id=user["id"],
                    module_id="",
                    current_unit_id="",
                    language=user["preferred_language"],
                    country=user.get("country") or "CI",
                    level=user.get("current_level") or 1,
                    module_number=1,
                )
            except Exception as prefetch_exc:
                logger.warning(
                    "Failed to dispatch prefetch task on email OTP registration",
                    user_id=user["id"],
                    error=str(prefetch_exc),
                )

            logger.info("Email OTP registration completed", user_id=user["id"], email=user["email"])

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
                "user": {**user, "role": user_obj.role},
            }

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Email OTP registration verification failed", otp_id=otp_id, error=str(e))
            raise AuthenticationError(f"Verification failed: {e}")

    async def send_login_otp(self, email: str, ip_address: str | None = None) -> dict[str, Any]:
        """Send OTP for login verification.

        Args:
            email: User email
            ip_address: Client IP address for rate limiting

        Returns:
            Dict with OTP details

        Raises:
            AuthenticationError: If user not found or OTP sending fails
        """
        try:
            # Get user to check language preference
            user = await self.db.scalar(select(User).where(User.email == email))
            if not user:
                # Don't reveal if email exists or not
                raise AuthenticationError("Invalid credentials")

            # Send login OTP
            otp_result = await self.email_otp_service.send_login_otp(
                email, user.preferred_language, ip_address
            )

            logger.info("Login OTP sent", email=email)

            return {
                "otp_id": otp_result["otp_id"],
                "expires_at": otp_result["expires_at"],
                "expires_in_seconds": otp_result["expires_in_seconds"],
                "message": "Login verification code sent to your email",
            }

        except AuthenticationError:
            raise
        except Exception as e:
            logger.error("Failed to send login OTP", email=email, error=str(e))
            raise AuthenticationError("Failed to send login verification code")

    async def register_user_with_password(
        self,
        identifier: str,
        password: str,
        name: str,
        preferred_language: str = "fr",
        country: str | None = None,
        professional_role: str | None = None,
        ip_address: str | None = None,
    ) -> dict[str, Any]:
        """Register a new user with email or phone + password.

        Args:
            identifier: Email address (contains @) or phone number
            password: Plaintext password (min 6 chars)
            name: User full name
            preferred_language: User preferred language (fr/en)
            country: User's country (ECOWAS code)
            professional_role: Professional role

        Returns:
            TokenResponse dict with access token and user info

        Raises:
            AuthenticationError: If user already exists or password invalid
        """
        try:
            is_email = "@" in identifier
            phone: str | None = identifier if not is_email else None
            email: str | None = identifier if is_email else f"{phone}@sira.app"

            existing_user = await self.db.scalar(
                select(User).where(
                    or_(
                        User.email == email,
                        User.phone_number == phone if phone else False,
                    )
                )
            )
            if existing_user:
                raise AuthenticationError("User already exists")

            try:
                self.password_service.validate_password(password)
            except ValueError as exc:
                raise AuthenticationError(str(exc))

            hashed = self.password_service.hash_password(password)

            initial_role = (
                UserRole.admin
                if email and settings.admin_email and email.lower() == settings.admin_email.lower()
                else UserRole.user
            )

            user = User(
                id=uuid4(),
                email=email,
                phone_number=phone,
                name=name,
                preferred_language=preferred_language,
                country=country,
                professional_role=professional_role,
                current_level=1,
                streak_days=0,
                role=initial_role,
                password_hash=hashed,
                failed_password_attempts=0,
                last_active=datetime.utcnow(),
                created_at=datetime.utcnow(),
            )
            self.db.add(user)

            refresh_token = self.jwt_service.create_refresh_token()
            refresh_record = RefreshToken(
                id=uuid4(),
                user_id=user.id,
                token_hash=self.jwt_service.hash_token(refresh_token),
                expires_at=self.jwt_service.get_token_expiry("refresh"),
                created_at=datetime.utcnow(),
            )
            self.db.add(refresh_record)

            await self.db.commit()

            if initial_role == UserRole.admin:
                from app.domain.services.subscription_service import SubscriptionService

                await SubscriptionService().ensure_admin_subscription(user.id, self.db)

            access_token = self.jwt_service.create_access_token(
                user_id=str(user.id),
                email=email or "",
                phone_number=user.phone_number,
                preferred_language=user.preferred_language,
                country=user.country,
                current_level=user.current_level,
                role=user.role.value,
            )

            if email:
                await self.email_service.send_welcome_email(email, name, preferred_language)

            try:
                from app.tasks.content_generation import prefetch_next_lessons_task

                prefetch_next_lessons_task.delay(
                    user_id=str(user.id),
                    module_id="",
                    current_unit_id="",
                    language=user.preferred_language,
                    country=user.country or "CI",
                    level=user.current_level or 1,
                    module_number=1,
                )
            except Exception as prefetch_exc:
                logger.warning(
                    "Failed to dispatch prefetch task on password registration",
                    user_id=str(user.id),
                    error=str(prefetch_exc),
                )

            logger.info(
                "User registered with password", user_id=str(user.id), identifier=identifier
            )

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
                "user": {
                    "id": str(user.id),
                    "email": user.email,
                    "name": user.name,
                    "preferred_language": user.preferred_language,
                    "country": user.country,
                    "current_level": user.current_level,
                    "role": user.role,
                },
            }

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Password registration failed", identifier=identifier, error=str(e))
            raise AuthenticationError(f"Registration failed: {e}")

    async def login_with_password(
        self, identifier: str, password: str, ip_address: str | None = None
    ) -> dict[str, Any]:
        """Login with email or phone + password.

        Args:
            identifier: Email address or phone number
            password: Plaintext password

        Returns:
            TokenResponse dict with access token and user info

        Raises:
            AuthenticationError: If credentials invalid or account locked
        """
        try:
            is_email = "@" in identifier
            email: str | None = identifier if is_email else None
            phone: str | None = identifier if not is_email else None

            user = await self.db.scalar(
                select(User).where(
                    or_(
                        User.email == email if email else False,
                        User.phone_number == phone if phone else False,
                    )
                )
            )
            if not user:
                raise AuthenticationError("Invalid credentials")

            if not user.password_hash:
                raise AuthenticationError("Invalid credentials")

            _cache = SettingsCache.instance()
            _MAX_FAILED = _cache.get("auth-max-failed-password-attempts", 10)
            _LOCKOUT_MINUTES = _cache.get("auth-password-lockout-minutes", 15)

            remaining = _lock_remaining_minutes(user.password_locked_until)
            if remaining is not None:
                raise AuthenticationError(
                    f"Account temporarily locked due to too many failed attempts. "
                    f"Try again in {remaining} minute(s)."
                )

            is_valid = self.password_service.verify_password(password, user.password_hash)

            if not is_valid:
                user.failed_password_attempts = (user.failed_password_attempts or 0) + 1
                if user.failed_password_attempts >= _MAX_FAILED:
                    user.password_locked_until = datetime.now(UTC) + timedelta(
                        minutes=_LOCKOUT_MINUTES
                    )
                    user.failed_password_attempts = 0
                    await self.db.commit()
                    raise AuthenticationError(
                        f"Account locked for {_LOCKOUT_MINUTES} minutes after too many failed attempts."
                    )
                await self.db.commit()
                raise AuthenticationError("Invalid credentials")

            user.failed_password_attempts = 0
            user.password_locked_until = None
            user.last_active = datetime.utcnow()

            access_token = self.jwt_service.create_access_token(
                user_id=str(user.id),
                email=user.email or "",
                phone_number=user.phone_number,
                preferred_language=user.preferred_language,
                country=user.country,
                current_level=user.current_level,
                role=user.role.value,
            )

            refresh_token = self.jwt_service.create_refresh_token()
            refresh_record = RefreshToken(
                id=uuid4(),
                user_id=user.id,
                token_hash=self.jwt_service.hash_token(refresh_token),
                expires_at=self.jwt_service.get_token_expiry("refresh"),
                created_at=datetime.utcnow(),
                last_used_at=datetime.utcnow(),
            )
            self.db.add(refresh_record)

            await self.db.commit()

            logger.info("User logged in with password", user_id=str(user.id), identifier=identifier)

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
                "user": {
                    "id": str(user.id),
                    "email": user.email,
                    "name": user.name,
                    "preferred_language": user.preferred_language,
                    "country": user.country,
                    "current_level": user.current_level,
                    "role": user.role,
                },
            }

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Password login failed", identifier=identifier, error=str(e))
            raise AuthenticationError(f"Login failed: {e}")

    async def request_password_reset(self, identifier: str, ip_address: str | None = None) -> bool:
        """Request a password reset token for a user.

        Args:
            identifier: Email address or phone number
            ip_address: Client IP address

        Returns:
            True always (don't reveal user existence)
        """
        try:
            is_email = "@" in identifier
            email: str | None = identifier if is_email else None
            phone: str | None = identifier if not is_email else None

            user = await self.db.scalar(
                select(User).where(
                    or_(
                        User.email == email if email else False,
                        User.phone_number == phone if phone else False,
                    )
                )
            )
            if not user:
                logger.warning(
                    "Password reset requested for non-existent identifier",
                    identifier=identifier,
                )
                return True

            reset_token = self.jwt_service.generate_magic_link_token()
            token_hash = self.jwt_service.hash_token(reset_token)

            await self.db.execute(
                delete(PasswordResetToken).where(
                    and_(
                        PasswordResetToken.user_id == user.id,
                        PasswordResetToken.expires_at < datetime.utcnow(),
                    )
                )
            )

            reset_record = PasswordResetToken(
                id=uuid4(),
                user_id=user.id,
                token_hash=token_hash,
                expires_at=datetime.utcnow() + timedelta(hours=1),
                created_at=datetime.utcnow(),
                ip_address=ip_address,
            )
            self.db.add(reset_record)

            await self.db.commit()

            if user.email:
                await self.email_service.send_magic_link(
                    user.email, reset_token, user.preferred_language
                )

            logger.info("Password reset requested", user_id=str(user.id))
            return True

        except Exception as e:
            await self.db.rollback()
            logger.error("Password reset request failed", identifier=identifier, error=str(e))
            return True

    async def complete_password_reset(self, token: str, new_password: str) -> bool:
        """Complete a password reset using a reset token.

        Args:
            token: Password reset token
            new_password: New plaintext password

        Returns:
            True if reset was successful

        Raises:
            AuthenticationError: If token invalid or password too weak
        """
        try:
            token_hash = self.jwt_service.hash_token(token)
            reset_record = await self.db.scalar(
                select(PasswordResetToken).where(
                    and_(
                        PasswordResetToken.token_hash == token_hash,
                        PasswordResetToken.expires_at > datetime.utcnow(),
                        PasswordResetToken.used_at.is_(None),
                    )
                )
            )

            if not reset_record:
                raise AuthenticationError("Invalid or expired password reset token")

            user = await self.db.scalar(select(User).where(User.id == reset_record.user_id))
            if not user:
                raise AuthenticationError("User not found")

            try:
                self.password_service.validate_password(new_password)
            except ValueError as exc:
                raise AuthenticationError(str(exc))

            user.password_hash = self.password_service.hash_password(new_password)
            user.failed_password_attempts = 0
            user.password_locked_until = None

            reset_record.used_at = datetime.utcnow()

            await self.db.commit()

            logger.info("Password reset completed", user_id=str(user.id))
            return True

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Password reset completion failed", error=str(e))
            raise AuthenticationError(f"Password reset failed: {e}")

    async def verify_login_otp(
        self, otp_id: str, otp_code: str, ip_address: str | None = None
    ) -> dict[str, Any]:
        """Verify login OTP and authenticate user.

        Args:
            otp_id: OTP record ID
            otp_code: 6-digit OTP code
            ip_address: Client IP address

        Returns:
            Dict with access token and user info

        Raises:
            AuthenticationError: If verification fails
        """
        try:
            # Verify OTP
            otp_result = await self.email_otp_service.verify_otp(otp_id, otp_code, ip_address)

            if not otp_result["verified"] or otp_result["purpose"] != "login":
                raise AuthenticationError("Invalid OTP verification")

            # Get user
            user = otp_result.get("user")
            if not user:
                raise AuthenticationError("User not found after OTP verification")

            user_obj = await self.db.scalar(select(User).where(User.id == UUID(user["id"])))
            if not user_obj:
                raise AuthenticationError("User not found")

            # Update user activity
            user_obj.last_active = datetime.utcnow()

            # Create tokens
            access_token = self.jwt_service.create_access_token(
                user_id=user["id"],
                email=user["email"],
                phone_number=user.get("phone_number"),
                preferred_language=user["preferred_language"],
                country=user["country"],
                current_level=user["current_level"],
                role=user_obj.role.value,
            )

            refresh_token = self.jwt_service.create_refresh_token()
            refresh_record = RefreshToken(
                id=uuid4(),
                user_id=user_obj.id,
                token_hash=self.jwt_service.hash_token(refresh_token),
                expires_at=self.jwt_service.get_token_expiry("refresh"),
                created_at=datetime.utcnow(),
                last_used_at=datetime.utcnow(),
            )
            self.db.add(refresh_record)

            await self.db.commit()

            logger.info("Login OTP verification successful", email=user["email"])

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
                "user": {**user, "role": user_obj.role},
            }

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Login OTP verification failed", otp_id=otp_id, error=str(e))
            raise AuthenticationError(f"Login verification failed: {e}")

    # =========================================================================
    # Phone OTP (WhatsApp) — registration + login
    # =========================================================================

    async def register_user_with_phone_otp(
        self,
        phone_number: str,
        name: str,
        preferred_language: str = "fr",
        country: str | None = None,
        professional_role: str | None = None,
        ip_address: str | None = None,
    ) -> dict[str, Any]:
        """Register a phone-only user and send a WhatsApp OTP.

        Mirrors register_user_with_email_otp. The user record is created
        without TOTP/password; verifying the OTP issues the auth tokens.
        """
        try:
            try:
                phone = normalize_phone(phone_number)
            except PhoneOTPError as e:
                raise AuthenticationError(str(e))

            existing = await self.db.scalar(select(User).where(User.phone_number == phone))
            if existing:
                raise AuthenticationError("User already exists")

            user = User(
                id=uuid4(),
                email=None,
                phone_number=phone,
                name=name,
                preferred_language=preferred_language,
                country=country,
                professional_role=professional_role,
                current_level=1,
                streak_days=0,
                role=UserRole.user,
                last_active=datetime.utcnow(),
                created_at=datetime.utcnow(),
            )
            self.db.add(user)
            await self.db.commit()

            try:
                otp_result = await self.phone_otp_service.send_registration_otp(
                    phone, user.id, preferred_language, ip_address
                )
            except PhoneOTPError as e:
                # Roll back the user creation so a failed send doesn't strand
                # an unverified record that would block re-registration.
                await self.db.delete(user)
                await self.db.commit()
                raise AuthenticationError(str(e))

            logger.info(
                "User registration with phone OTP initiated",
                user_id=str(user.id),
                phone=phone,
            )

            return {
                "user_id": str(user.id),
                "phone_number": phone,
                "name": name,
                "verification_method": "phone_otp",
                "channel": "whatsapp",
                "otp_id": otp_result["otp_id"],
                "expires_at": otp_result["expires_at"],
                "expires_in_seconds": otp_result["expires_in_seconds"],
            }

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Phone OTP registration failed", phone=phone_number, error=str(e))
            raise AuthenticationError(f"Registration failed: {e}")

    async def verify_phone_otp_registration(
        self, otp_id: str, otp_code: str, ip_address: str | None = None
    ) -> dict[str, Any]:
        """Verify phone OTP and complete registration. Returns auth tokens."""
        try:
            try:
                otp_result = await self.phone_otp_service.verify_otp(otp_id, otp_code, ip_address)
            except PhoneOTPError as e:
                raise AuthenticationError(str(e))

            if not otp_result["verified"] or otp_result["purpose"] != "registration":
                raise AuthenticationError("Invalid OTP verification")

            user = otp_result.get("user")
            if not user:
                raise AuthenticationError("User not found after OTP verification")

            user_obj = await self.db.scalar(select(User).where(User.id == UUID(user["id"])))
            if not user_obj:
                raise AuthenticationError("User not found")

            access_token = self.jwt_service.create_access_token(
                user_id=user["id"],
                email=user.get("email"),
                phone_number=user.get("phone_number"),
                preferred_language=user["preferred_language"],
                country=user["country"],
                current_level=user["current_level"],
                role=user_obj.role.value,
            )

            refresh_token = self.jwt_service.create_refresh_token()
            refresh_record = RefreshToken(
                id=uuid4(),
                user_id=user_obj.id,
                token_hash=self.jwt_service.hash_token(refresh_token),
                expires_at=self.jwt_service.get_token_expiry("refresh"),
                created_at=datetime.utcnow(),
            )
            self.db.add(refresh_record)
            await self.db.commit()

            logger.info(
                "Phone OTP registration completed",
                user_id=user["id"],
                phone=user["phone_number"],
            )

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
                "user": {**user, "role": user_obj.role},
            }

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Phone OTP registration verification failed", otp_id=otp_id, error=str(e))
            raise AuthenticationError(f"Verification failed: {e}")

    async def send_login_phone_otp(
        self, phone_number: str, ip_address: str | None = None
    ) -> dict[str, Any]:
        """Send a WhatsApp OTP for login."""
        try:
            try:
                phone = normalize_phone(phone_number)
            except PhoneOTPError as e:
                raise AuthenticationError(str(e))

            user = await self.db.scalar(select(User).where(User.phone_number == phone))
            if not user:
                # Don't reveal whether the number is registered.
                raise AuthenticationError("Invalid credentials")

            try:
                otp_result = await self.phone_otp_service.send_login_otp(
                    phone, user.preferred_language, ip_address
                )
            except PhoneOTPError as e:
                raise AuthenticationError(str(e))

            logger.info("Login phone OTP sent", phone=phone)

            return {
                "otp_id": otp_result["otp_id"],
                "phone_number": phone,
                "expires_at": otp_result["expires_at"],
                "expires_in_seconds": otp_result["expires_in_seconds"],
                "message": "Login verification code sent via WhatsApp",
            }

        except AuthenticationError:
            raise
        except Exception as e:
            logger.error("Failed to send login phone OTP", phone=phone_number, error=str(e))
            raise AuthenticationError("Failed to send login verification code")

    async def verify_login_phone_otp(
        self, otp_id: str, otp_code: str, ip_address: str | None = None
    ) -> dict[str, Any]:
        """Verify a login phone OTP and issue auth tokens."""
        try:
            try:
                otp_result = await self.phone_otp_service.verify_otp(otp_id, otp_code, ip_address)
            except PhoneOTPError as e:
                raise AuthenticationError(str(e))

            if not otp_result["verified"] or otp_result["purpose"] != "login":
                raise AuthenticationError("Invalid OTP verification")

            user = otp_result.get("user")
            if not user:
                raise AuthenticationError("User not found after OTP verification")

            user_obj = await self.db.scalar(select(User).where(User.id == UUID(user["id"])))
            if not user_obj:
                raise AuthenticationError("User not found")

            user_obj.last_active = datetime.utcnow()

            access_token = self.jwt_service.create_access_token(
                user_id=user["id"],
                email=user.get("email"),
                phone_number=user.get("phone_number"),
                preferred_language=user["preferred_language"],
                country=user["country"],
                current_level=user["current_level"],
                role=user_obj.role.value,
            )

            refresh_token = self.jwt_service.create_refresh_token()
            refresh_record = RefreshToken(
                id=uuid4(),
                user_id=user_obj.id,
                token_hash=self.jwt_service.hash_token(refresh_token),
                expires_at=self.jwt_service.get_token_expiry("refresh"),
                created_at=datetime.utcnow(),
                last_used_at=datetime.utcnow(),
            )
            self.db.add(refresh_record)
            await self.db.commit()

            logger.info("Login phone OTP verification successful", phone=user["phone_number"])

            return {
                "access_token": access_token,
                "refresh_token": refresh_token,
                "token_type": "bearer",
                "expires_in": self.jwt_service.access_token_expire_minutes * 60,
                "user": {**user, "role": user_obj.role},
            }

        except AuthenticationError:
            await self.db.rollback()
            raise
        except Exception as e:
            await self.db.rollback()
            logger.error("Login phone OTP verification failed", otp_id=otp_id, error=str(e))
            raise AuthenticationError(f"Login verification failed: {e}")
