"""Provider-independent retrieval errors shared with runner diagnostics."""


class QueryLengthError(ValueError):
    """Query exceeds the frozen encoder limit; truncation/retry is forbidden."""

    def __init__(self, message="query token overflow: no truncation or fallback", *,
                 token_count=None, token_limit=None):
        if token_count is not None and (type(token_count) is not int or token_count < 0):
            raise TypeError("token_count must be a nonnegative integer or null")
        if token_limit is not None and (type(token_limit) is not int or token_limit < 1):
            raise TypeError("token_limit must be a positive integer or null")
        self.token_count = token_count
        self.token_limit = token_limit
        super().__init__(message)


class QueryConstructionError(ValueError):
    """Semantic content cannot fit; no encoder/search call is authorized."""

    def __init__(self, observation):
        self.observation = observation
        super().__init__("MANDATORY_QUERY_CONTENT_EXCEEDS_FROZEN_BUDGET")
