"""Expected failures shared by the authentication and service layers."""


class AppError(Exception):
    pass


class InvalidSession(AppError):
    pass


class IdentityUnavailable(AppError):
    pass


class AuditEventMissing(AppError):
    pass


class AccountMissing(AppError):
    pass


class AccessDenied(AppError):
    pass


class MfaRequired(AccessDenied):
    pass


class AccountSuspended(AccessDenied):
    pass


class UsernameTaken(AppError):
    pass


class ProfileExists(AppError):
    pass


class ProfileMissing(AppError):
    pass


class ProfileVersionConflict(AppError):
    pass


class InvalidCursor(AppError):
    pass


class PictureTooLarge(AppError):
    pass


class UnsupportedPicture(AppError):
    pass


class InvalidPicture(AppError):
    pass


class ProcessingUnavailable(AppError):
    pass


class PictureNotFound(AppError):
    pass


class BadMultipart(AppError):
    pass


class PictureRateLimited(AppError):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
