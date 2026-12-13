import logging
import secrets
from functools import cached_property

from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """All configuration comes from the environment (or a local .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "Jarvis"
    DEBUG:    bool = False
    TIMEZONE: str = "America/Toronto"

    # AI
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL:   str = "gpt-4o-mini"
    # Seconds to wait for one OpenAI reply (one retry on failure).
    OPENAI_TIMEOUT_SECONDS: float = 12

    # Infrastructure
    DATABASE_URL: str = "postgresql+asyncpg://jarvis:jarvis@localhost:5432/jarvis"
    REDIS_URL:    str = "redis://localhost:6379"

    # Google Maps
    GOOGLE_MAPS_API_KEY: str = ""
    DEFAULT_LOCATION:    str = "Toronto, ON"

    # Google Calendar, a shared service-account calendar, used when the user
    # has not connected their own Google account.
    GOOGLE_CALENDAR_CREDENTIALS: str = ""
    GOOGLE_CALENDAR_ID:          str = ""

    # Google OAuth (sign-in + per-user calendar access)
    GOOGLE_CLIENT_ID:     str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI:  str = "http://localhost:8000/auth/google/callback"
    FRONTEND_URL:         str = "http://localhost:3000"

    # Twilio
    TWILIO_ACCOUNT_SID:  str = ""
    TWILIO_AUTH_TOKEN:   str = ""
    TWILIO_PHONE_NUMBER: str = ""
    VALIDATE_TWILIO_SIGNATURE: bool = True
    # Safety valve: while set, every outbound call goes to this number instead
    # of the business that was found.
    TEST_BUSINESS_PHONE: str = ""
    # Real businesses are only dialled when this is explicitly enabled.
    ALLOW_REAL_BUSINESS_CALLS: bool = False
    MAX_CALL_TURNS: int = 12
    # Real calls to businesses one account can place per day (0 = no cap). Each
    # costs Twilio time, and one request can dial several places.
    MAX_CALLS_PER_DAY: int = 25
    # Local hours (TIMEZONE) Jarvis may phone businesses, "HH:MM-HH:MM"; blank = any
    # time. Not applied in test mode, where calls ring your own phone.
    BUSINESS_CALL_HOURS: str = "08:00-21:00"
    # How long call records and transcripts stay in the Calls tab.
    CALL_HISTORY_DAYS: int = 30
    # Ask the user before any real call is placed.
    REQUIRE_CALL_APPROVAL: bool = True
    # How many businesses to try for one booking (the first + alternatives).
    MAX_CALL_ATTEMPTS: int = 3
    # "Hold for me": give up after this long in a phone menu / on hold.
    MAX_HOLD_MINUTES: int = 30
    # Menu choices before Jarvis decides it is stuck in a phone menu loop.
    MAX_MENU_STEPS: int = 15
    # Twilio hard stop for a hold call, on top of MAX_HOLD_MINUTES: time for the
    # user to actually talk to the person once connected.
    MAX_CONNECTED_MINUTES: int = 60
    # Call screening: unknown callers to the Twilio number get Jarvis, who takes a
    # message for the number's owner. The owner is the account with this email,
    # or the first account created when it's blank.
    CALL_SCREENING: bool = True
    SCREENING_OWNER_EMAIL: str = ""
    MAX_SCREEN_TURNS: int = 4
    # Screened calls taken from one number per hour; more are rejected (0 = no limit).
    SCREEN_CALLS_PER_HOUR: int = 5
    # Morning briefing call (opt-in per user): the default time in TIMEZONE, and how
    # late a briefing may still go out if the worker was down at that time.
    BRIEFING_DEFAULT_TIME: str = "08:00"
    BRIEFING_GRACE_MINUTES: int = 60

    # ElevenLabs
    ELEVENLABS_API_KEY:  str = ""
    ELEVENLABS_VOICE_ID: str = "cjVigY5qzO86Huf0OWal"
    AUDIO_DIR:           str = "/tmp/jarvis-audio"
    # Cached speech nobody has used for this long is deleted (daily, by the worker).
    AUDIO_KEEP_DAYS:     int = 7

    # Public URL Twilio uses to reach the API. Falls back to NGROK_URL, then to
    # asking the local ngrok agent.
    PUBLIC_URL: str = ""
    NGROK_URL:  str = ""
    NGROK_API_URLS: str = "http://ngrok:4040,http://localhost:4040"

    SECRET_KEY: str = ""
    TOKEN_EXPIRE_DAYS: int = 30

    # A task still queued/planning/running after this long was dropped by a restart;
    # the worker marks it failed so the dashboard stops spinning.
    STALE_TASK_MINUTES: int = 15

    # Rate limits (requests per window; 0 turns a limit off). Login is counted per
    # IP and email, sign-up per IP, commands per account since each one costs an
    # OpenAI call and can lead to phone calls.
    LOGIN_RATE_LIMIT:    int = 10
    LOGIN_RATE_WINDOW:   int = 15 * 60
    # Per email from any IP, since the client IP comes from X-Forwarded-For and
    # can be faked. Higher, so a stranger can't easily lock someone out.
    LOGIN_ACCOUNT_RATE_LIMIT: int = 50
    REGISTER_RATE_LIMIT: int = 5
    REGISTER_RATE_WINDOW: int = 60 * 60
    COMMAND_RATE_LIMIT:  int = 30
    COMMAND_RATE_WINDOW: int = 60 * 60
    # Calendar feed fetches per minute per network (the feed URL needs no sign-in).
    CALENDAR_FEED_RATE_LIMIT: int = 60

    @cached_property
    def jwt_secret(self) -> str:
        if self.SECRET_KEY:
            if len(self.SECRET_KEY.encode()) < 32:
                logger.warning("SECRET_KEY is shorter than 32 bytes, which is weak for signing sign-in tokens. "
                               "Generate a new one (see .env.example).")
            return self.SECRET_KEY
        logger.warning(
            "SECRET_KEY is not set, using a random key. Sessions will not survive a restart."
        )
        return secrets.token_urlsafe(48)

    @property
    def cors_origins(self) -> list[str]:
        origins = {self.FRONTEND_URL.rstrip("/"), "http://localhost:3000", "http://127.0.0.1:3000"}
        return sorted(origins)

    @property
    def openai_configured(self) -> bool:
        return bool(self.OPENAI_API_KEY)

    @property
    def maps_configured(self) -> bool:
        return bool(self.GOOGLE_MAPS_API_KEY)

    @property
    def twilio_configured(self) -> bool:
        return bool(self.TWILIO_ACCOUNT_SID and self.TWILIO_AUTH_TOKEN and self.TWILIO_PHONE_NUMBER)

    @property
    def service_calendar_configured(self) -> bool:
        return bool(self.GOOGLE_CALENDAR_CREDENTIALS and self.GOOGLE_CALENDAR_ID)

    @property
    def google_oauth_configured(self) -> bool:
        return bool(self.GOOGLE_CLIENT_ID and self.GOOGLE_CLIENT_SECRET)


settings = Settings()
