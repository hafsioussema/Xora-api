import time
import structlog

logger = structlog.get_logger(__name__)

class CircuitBreaker:
    """
    In-memory software circuit breaker.
    Prevents endless retries/timeouts to dead downstream APIs.
    """
    def __init__(self, failure_threshold: int = 3, recovery_timeout_sec: int = 300):
        self.failure_threshold = failure_threshold
        self.recovery_timeout_sec = recovery_timeout_sec
        self.failures = {}
        self.last_failed_at = {}

    def check(self, source_name: str) -> None:
        """Raises Exception if circuit is OPEN."""
        fails = self.failures.get(source_name, 0)
        if fails >= self.failure_threshold:
            last_fail = self.last_failed_at.get(source_name, 0)
            if time.time() - last_fail < self.recovery_timeout_sec:
                raise Exception(f"Circuit OPEN for '{source_name}'. Skipping external call.")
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
