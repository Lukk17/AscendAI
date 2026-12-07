from ascend_python_common.errors import INTERNAL, VALIDATION, ErrorRegistry, ProblemCode

from src.service.dependency_outage import DependencyUnavailableError

DEPENDENCY_UNAVAILABLE = ProblemCode("dependency_unavailable", 503)


def build_error_registry() -> ErrorRegistry:
    registry = ErrorRegistry(internal_code=INTERNAL)
    registry.register(ValueError, VALIDATION, str)
    registry.register(DependencyUnavailableError, DEPENDENCY_UNAVAILABLE, str, expected=True)
    return registry


error_registry = build_error_registry()
