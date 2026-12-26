"""Expected failures shared by the authentication and service layers."""


class AppError(Exception):
    pass


class InvalidSession(AppError):
    pass


class IdentityUnavailable(AppError):
    pass


class AccountMissing(AppError):
    pass


class AccessDenied(AppError):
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
