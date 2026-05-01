import time
import structlog

logger = structlog.get_logger(__name__)


class CircuitOpenError(Exception):
    """Raised when a circuit breaker is in the OPEN state."""

    def __init__(self, source_name: str):
        self.source_name = source_name
        super().__init__(f"Circuit OPEN for '{source_name}'. Skipping external call.")


class CircuitBreaker:
    """
    In-memory software circuit breaker.
    Prevents endless retries/timeouts to dead downstream APIs.
    """
    def __init__(self, failure_threshold: int = 3, recovery_timeout_sec: int = 300):
        self.failure_threshold = failure_threshold
        self.recovery_timeout_sec = recovery_timeout_sec
        self.failures: dict[str, int] = {}
        self.last_failed_at: dict[str, float] = {}

    def check(self, source_name: str) -> None:
        """Raises CircuitOpenError if circuit is OPEN."""
        fails = self.failures.get(source_name, 0)
        if fails >= self.failure_threshold:
            last_fail = self.last_failed_at.get(source_name, 0)
            if time.time() - last_fail < self.recovery_timeout_sec:
                raise CircuitOpenError(source_name)
            # Entering half-open state

    def record_success(self, source_name: str) -> None:
        """Reset failures to 0 on success."""
        if self.failures.get(source_name, 0) > 0:
            logger.info("Circuit CLOSED for '%s'. Service restored.", source_name)
            self.failures[source_name] = 0

    def record_failure(self, source_name: str) -> None:
        """Increment failure counter."""
        self.failures[source_name] = self.failures.get(source_name, 0) + 1
        self.last_failed_at[source_name] = time.time()

        if self.failures[source_name] == self.failure_threshold:
            logger.warning("Circuit OPENED for '%s' due to sustained failures.", source_name)


# Global tracker for singleton orchestrators
global_circuit_breaker = CircuitBreaker()
