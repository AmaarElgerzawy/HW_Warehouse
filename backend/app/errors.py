"""One error shape for the whole API: {"code", "error", "details"}. The UI translates `code`."""


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: list | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or []

    def body(self) -> dict:
        return {"code": self.code, "error": self.message, "details": self.details}


def not_found(what: str) -> ApiError:
    return ApiError(404, "not_found", f"{what} not found")
