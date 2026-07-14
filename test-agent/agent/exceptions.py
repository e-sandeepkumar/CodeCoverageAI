"""Custom exception hierarchy for the Intelligent Test Case Agent."""


class TestAgentError(Exception):
    """Base class for all agent errors."""


class ParsingError(TestAgentError):
    """Raised when a Java source file cannot be parsed."""


class MavenExecutionError(TestAgentError):
    """Raised when a Maven invocation fails unrecoverably."""

    def __init__(self, message: str, stdout: str = "", stderr: str = "", exit_code: int = -1):
        super().__init__(message)
        self.stdout = stdout
        self.stderr = stderr
        self.exit_code = exit_code


class CoverageDataMissingError(TestAgentError):
    """Raised when jacoco.xml is missing or unreadable after a Maven run."""


class LLMGenerationError(TestAgentError):
    """Raised when the LLM fails to produce usable test code."""


class TestUpdateError(TestAgentError):
    """Raised when inserting generated methods into a test class fails."""


class GitOperationError(TestAgentError):
    """Raised when a git operation (branch/diff/commit) fails."""


class ConfigurationError(TestAgentError):
    """Raised when the agent configuration is invalid."""


class PomModificationError(TestAgentError):
    """Raised when pom.xml exists but can't be safely modified (e.g. no
    recognizable <project> element to anchor an insertion to)."""
