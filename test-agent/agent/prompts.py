"""Prompt templates and response parsing for LLM-based test generation.

Everything here is built around one rule: send the smallest possible
context (the uncovered method bodies + the existing test class for style,
never the whole project) and get back a response we can parse with plain
regex, not a fragile JSON-with-code-inside-it blob.
"""
from __future__ import annotations

import re

from agent.models import ClassInfo, GeneratedTestMethod, MethodInfo, TestClassInfo

SYSTEM_PROMPT = """You are a senior Java test automation engineer. You write \
JUnit 5 + Mockito tests for Spring Boot applications that are precise, \
deterministic, and follow the existing test file's own conventions exactly \
(mocking style, naming pattern, assertion library, formatting).

Rules:
- Generate ONLY the test methods requested. Never rewrite existing tests.
- Match the existing test class's naming convention and mocking style.
- Cover the specific uncovered method(s) given, including realistic edge \
cases (null arguments, empty collections, exceptions, invalid input, \
boundary values, Optional.empty(), repository returning null or throwing, \
service-level exceptions, controller HTTP error paths) where applicable to \
that method's signature and behavior.
- Every generated method must be a complete, compilable JUnit 5 test method \
including its @Test (or @ParameterizedTest) annotation.
- Do not invent fields, methods, or types that are not shown in the \
provided source. If a mock is needed for a dependency, use the class's \
actual field name and type.
- Output must follow the exact block format described below. Do not add \
any prose, explanation, or markdown code fences outside the blocks.
"""

_CONTROLLER_GUIDANCE_NEW = """This is a Controller with no existing test file. \
A fresh skeleton has been created with a class-level `mockMvc` field, built \
via `MockMvcBuilders.standaloneSetup(...)` in a `@BeforeEach` method — use \
`mockMvc.perform(...)` against that field, against the class's own request \
mappings, never call the handler method directly in Java. Mock ONLY the \
Service-layer field(s) listed above (never mock DAO/Repository types the \
controller doesn't depend on directly). For each scenario assert HTTP \
status, and where applicable response body / JSON field values \
(jsonPath(...)), validation-failure responses (4xx), and exception-mapped \
responses.
"""

_CONTROLLER_GUIDANCE_EXISTING = """This is a Controller. The existing test \
class shown below already establishes its own convention for obtaining \
MockMvc and mocks — e.g. a class-level MockMvc field vs. building MockMvc \
locally inside each test method via MockMvcBuilders.standaloneSetup(...). \
Follow that EXACT existing convention; do not introduce a class-level \
`mockMvc` field if the existing tests build it per-method, or vice versa — \
a generated method that references a field the file doesn't actually \
declare will not compile. Mock ONLY the Service-layer field(s) listed \
above. For each scenario assert HTTP status, and where applicable response \
body / JSON field values, validation-failure responses (4xx), and \
exception-mapped responses.
"""

_CALL_RE = re.compile(r"\b(\w+)\.(\w+)\s*\(")


def _extract_dependency_calls(method: MethodInfo, class_info: ClassInfo) -> list[str]:
    """Regex-scans the method body (already in hand, no extra file reads or
    tokens) for calls against the class's own dependency fields, so the
    prompt can state the real downstream method name instead of asking the
    LLM to guess it — this is the call-chain trace from Step 1, done for
    free since MethodInfo.source is already local data."""
    dependency_names = {f.name for f in class_info.dependency_fields}
    seen: set[tuple[str, str]] = set()
    calls: list[str] = []
    for field_name, call_name in _CALL_RE.findall(method.source):
        if field_name in dependency_names and (field_name, call_name) not in seen:
            seen.add((field_name, call_name))
            calls.append(f"{field_name}.{call_name}(...)")
    return calls


_RESPONSE_FORMAT_INSTRUCTIONS = """Respond using exactly this format, one \
IMPORTS block (optional, only if new imports are required beyond what the \
test class already has) followed by one TEST block per generated method:

// === IMPORTS START ===
import static org.mockito.Mockito.verify;
// === IMPORTS END ===

// === TEST METHOD START: <methodName> ===
@Test
void <methodName>() {
    // arrange / act / assert
}
// === TEST METHOD END ===

Generate one TEST block per uncovered scenario. Method names must be unique \
and must not collide with any name in "Existing test method names" below.
"""


def _format_method_context(method: MethodInfo, class_info: ClassInfo) -> str:
    calls = _extract_dependency_calls(method, class_info)
    return (
        f"Method: {method.signature}\n"
        f"Returns: {method.return_type}\n"
        f"Annotations: {', '.join(method.annotations) or 'none'}\n"
        f"Throws: {', '.join(method.throws) or 'none'}\n"
        f"Branch count (complexity signal): {method.branch_count}\n"
        f"Calls (actual call chain, not guessed): {', '.join(calls) or 'none — no dependency calls in this method'}\n"
        f"Source:\n```java\n{method.source}\n```"
    )


def build_test_generation_prompt(
    class_info: ClassInfo,
    test_class_info: TestClassInfo,
    uncovered_methods: list[MethodInfo],
    edge_case_categories: list[str],
) -> str:
    """Builds the minimal-context user prompt for one generation call.

    Only the uncovered method bodies are sent from the source class (never
    the full file), plus the class's dependency list (for mocks) and the
    existing test file (for style). This is the core of the token-budget
    requirement.
    """
    deps = "\n".join(f"- {f.name}: {f.type}" for f in class_info.dependency_fields) or "- (no injected dependencies)"
    methods_block = "\n\n".join(_format_method_context(m, class_info) for m in uncovered_methods)
    existing_names = ", ".join(test_class_info.existing_test_method_names) or "(none yet)"

    existing_test_block = (
        f"Existing test class ({'style reference' if test_class_info.exists else 'does not exist yet, create fresh'}):\n"
        f"```java\n{test_class_info.source}\n```"
        if test_class_info.exists
        else "No existing test class. Create idiomatic JUnit 5 + Mockito tests from scratch, "
        "using @ExtendWith(MockitoExtension.class), @Mock for each dependency, and @InjectMocks for the class under test."
    )

    controller_block = ""
    if class_info.class_type.value == "CONTROLLER":
        controller_block = _CONTROLLER_GUIDANCE_EXISTING if test_class_info.exists else _CONTROLLER_GUIDANCE_NEW

    return f"""Class under test: {class_info.qualified_name}
Class type: {class_info.class_type.value}
Package: {class_info.package}
{controller_block}
Dependencies (mock these, and only these):
{deps}

Uncovered methods to cover (JaCoCo-verified, not guessed):
{methods_block}

{existing_test_block}

Existing test method names (do not duplicate or rename these): {existing_names}

Required edge-case categories to consider where applicable: {', '.join(edge_case_categories)}

{_RESPONSE_FORMAT_INSTRUCTIONS}"""


_TEST_METHOD_RE = re.compile(
    r"// === TEST METHOD START: (?P<name>\w+) ===\s*\n(?P<code>.*?)\n// === TEST METHOD END ===",
    re.DOTALL,
)
_IMPORTS_RE = re.compile(
    r"// === IMPORTS START ===\s*\n(?P<imports>.*?)\n// === IMPORTS END ===",
    re.DOTALL,
)


def parse_generated_response(response_text: str, target_method_name: str = "generated") -> tuple[list[GeneratedTestMethod], list[str]]:
    """Parses the block-formatted LLM response into structured methods."""
    methods: list[GeneratedTestMethod] = []
    for match in _TEST_METHOD_RE.finditer(response_text):
        name = match.group("name").strip()
        code = match.group("code").strip()
        methods.append(GeneratedTestMethod(name=name, code=code, target_method=target_method_name))

    imports: list[str] = []
    imports_match = _IMPORTS_RE.search(response_text)
    if imports_match:
        for line in imports_match.group("imports").splitlines():
            line = line.strip()
            if line.startswith("import "):
                # Normalized to the bare dotted form (no "import"/";"), matching
                # ClassInfo/TestClassInfo.imports, so callers can dedupe by set membership.
                imports.append(line[len("import "):].rstrip(";").strip())

    return methods, imports
