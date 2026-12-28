class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class NotFoundError(ApiError):
    def __init__(self, what: str):
        super().__init__(404, "not_found", f"{what} not found.")
