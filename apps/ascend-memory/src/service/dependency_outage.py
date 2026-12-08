import openai
from ascend_python_common.secret_masking import mask_or_withhold
from qdrant_client.http.exceptions import ResponseHandlingException

QDRANT_DEPENDENCY = "Qdrant"


class DependencyUnavailableError(Exception):
    def __init__(self, dependency: str, reason: str) -> None:
        super().__init__(f"{dependency} is unavailable: {reason}")
        self.dependency = dependency
        self.reason = reason


def dependency_outage(error: BaseException, provider: str) -> DependencyUnavailableError | None:
    if isinstance(error, openai.APIConnectionError):
        return DependencyUnavailableError(f"embedding API of provider {provider}", _root_reason(error))
    if isinstance(error, ResponseHandlingException):
        return DependencyUnavailableError(QDRANT_DEPENDENCY, _root_reason(error))
    return None


def _root_reason(error: BaseException) -> str:
    root = _root_cause(error)
    text = mask_or_withhold(str(root))
    if not text:
        return type(root).__name__
    return f"{type(root).__name__}: {text}"


def _root_cause(error: BaseException) -> BaseException:
    seen = {id(error)}
    current = error
    while True:
        following = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
        if following is None or id(following) in seen:
            return current
        seen.add(id(following))
        current = following
