# Intelligent Test Case Agent

Automatically improves JUnit test coverage for Java Spring Boot projects while
minimizing LLM token usage. It never regenerates whole test files — it reads
real JaCoCo coverage data, generates only the missing test methods, and
splices them into the existing test class.

## How it works

```
Scan (Controllers/Services/DAO-Repos/Util/Config; skip DTOs/Entities/Models)
   -> Parse (tree-sitter, fallback javalang): package, imports, methods,
      dependency fields (constructor- or @Autowired-injected), branches
   -> Locate matching test class (create skeleton if missing)
   -> pom.xml missing jacoco-maven-plugin? insert it (surgical, existing
      plugins/formatting untouched) before the first coverage run
   -> mvn clean test jacoco:report  ->  parse jacoco.xml (ground truth,
      never guessed)
   -> For each uncovered method, per class type:
        DAO/DAOImpl (JdbcTemplate/NamedParameterJdbcTemplate call with a
        recognized shape) -> templated deterministically, ZERO LLM calls
        anything else (Controller/Service logic, or a DAO call shape the
        templates don't cover) -> send ONLY that method's source + the
        real call-chain it makes into its own dependencies + the existing
        test file (for style) to GPT-5 mini via the Copilot bridge
   -> Splice new @Test methods into the existing file (imports/formatting/
      comments/existing tests untouched)
   -> mvn test  ->  auto-fix missing imports  ->  retry (bounded)
   -> mvn clean test jacoco:report again  ->  diff coverage
   -> Write Markdown report
```

Every step above is a real module, independently testable:

```
test-agent/
├── agent/
│   ├── parser.py       # Step 1-2: scan + classify + parse (tree-sitter/javalang)
│   ├── coverage.py      # Step 4/10: JaCoCo XML -> CoverageReport, before/after diff
│   ├── pom_manager.py    # Step 4: detect + surgically insert jacoco-maven-plugin if missing
│   ├── dao_generator.py # Step 4/7: deterministic JdbcTemplate/NamedParameterJdbcTemplate tests, no LLM
│   ├── generator.py     # Step 5/7/8: minimal-context LLM calls -> GeneratedTestMethod[]
│   ├── updater.py       # Step 3/6: locate test class, surgical splice, skeleton creation
│   ├── runner.py        # Step 4/9: mvn execution, failure parsing, import auto-fix
│   ├── git_manager.py   # backup branch, diff summary, optional commit
│   ├── cache.py         # content-hash cache for parsed ASTs + coverage
│   ├── report.py        # Step 10: Markdown report
│   ├── prompts.py       # prompt templates, call-chain extraction, block-format response parser
│   ├── models.py         # shared dataclasses (ClassInfo, MethodInfo, CoverageReport, ...)
│   ├── config.py         # YAML config loader
│   ├── exceptions.py     # typed exception hierarchy
│   └── main.py           # AgentPipeline orchestration + CLI
├── config/default_config.yaml
├── vscode-extension/copilot-test-bridge/  # exposes vscode.lm (GPT-5 mini) over localhost HTTP
├── bin/run-test-agent.sh  # IDE-agnostic wrapper: IntelliJ External Tools, VS Code Tasks, terminal
├── .vscode/tasks.json      # VS Code Task calling bin/run-test-agent.sh on ${workspaceFolder}
├── tests/                 # unit + integration tests for the agent itself
├── requirements.txt
└── pyproject.toml
```

## Installation

```bash
cd test-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# or: pip install -e ".[tree-sitter,langgraph,dev]"
```

Requirements: Python 3.12+, Java 17, Maven, and a Spring Boot project built
with Maven (`pom.xml` at the project root). If `pom.xml` doesn't already
declare `jacoco-maven-plugin`, the agent adds it automatically before the
first `mvn ... jacoco:report` run — a surgical text insertion (existing
plugins, comments, and formatting untouched), not a full-file rewrite. Set
`maven.auto_add_jacoco_plugin: false` in config to disable this and require
JaCoCo to already be configured instead.

`tree-sitter` + `tree-sitter-java` and `langgraph` are optional. If either is
missing, the agent logs it and falls back automatically — to `javalang` for
parsing, to a plain sequential pipeline for orchestration. Nothing hard-fails
because an optional dependency isn't installed.

### LLM backend: GitHub Copilot (default) or Anthropic

By default (`llm.provider: copilot`) the agent talks to GitHub Copilot Chat
through a small local bridge, pinned to **GPT-5 mini** and no other model.
There is no public Copilot REST API — Copilot Chat's models are only
reachable via VS Code's `vscode.lm` API, which only runs inside a VS Code
extension host — so `vscode-extension/copilot-test-bridge/` is a tiny
extension that exposes it over `http://127.0.0.1:4319`.

```bash
cd vscode-extension/copilot-test-bridge
npm install && npm run compile
# Press F5 in VS Code with this folder open (dev), or `npx vsce package`
# and install the .vsix for regular use. Requires Copilot Chat installed
# and signed in, with GPT-5 mini available in its model picker.
```

**Before your first real run**, run the **"Copilot Test Bridge: List
Available Models"** command in VS Code and confirm the exact family string
for GPT-5 mini matches `llm.model` in your config (GitHub controls that
catalog, not this project) — see
[vscode-extension/copilot-test-bridge/README.md](vscode-extension/copilot-test-bridge/README.md).
The bridge refuses to serve a response from any other model family, so a
mismatch fails loudly instead of silently generating tests with the wrong
model.

To use Claude instead, set `llm.provider: anthropic` in config, `pip install
anthropic` (or `pip install -e ".[anthropic]"`), and `export
ANTHROPIC_API_KEY=sk-ant-...`.

## Configuration

All behavior is driven by `config/default_config.yaml`. Copy it and override
what you need:

```yaml
project:
  root: "/path/to/your/spring-boot-project"

llm:
  provider: "copilot"          # or "anthropic"
  model: "gpt-5-mini"          # must match the Copilot model family exactly
  copilot_bridge_url: "http://127.0.0.1:4319"
  max_context_tokens: 6000     # generation trims context to stay under this

generation:
  max_retries: 3
  enable_deterministic_dao: true  # JdbcTemplate/NamedParameterJdbcTemplate DAO tests, zero LLM tokens
  edge_cases: [null_arguments, empty_collections, exceptions, ...]

git:
  enabled: true
  auto_commit: false          # diff is shown either way; commit is opt-in
```

See the file for the full set of options (scanning rules for what counts as
a Controller/Service/Repository/Util/Configuration class, Maven goals,
cache directory, report output path, logging).

## Running it

```bash
python -m agent.main --project-root /path/to/spring-boot-project
# or, after `pip install -e .`:
test-agent --project-root /path/to/spring-boot-project --config config/local_config.yaml
```

Flags: `--config`, `--report-path`, `--no-git`, `--clear-cache`.

### From VS Code or IntelliJ instead of a terminal

`bin/run-test-agent.sh <project-root>` is a thin wrapper around the
installed `test-agent` console script — it exists so both IDEs can point at
one script instead of duplicating the venv path in two places. It checks
the Copilot Test Bridge's `/v1/health` endpoint first and fails fast with a
clear message (not a stack trace) if it isn't reachable.

- **VS Code**: copy [.vscode/tasks.json](.vscode/tasks.json) into the
  Spring Boot project you're generating tests for (`${workspaceFolder}` in
  the task resolves to whatever project is open), then **Terminal → Run
  Task → "Test Coverage Agent: Improve Coverage"**.
- **IntelliJ IDEA**: **Settings → Tools → External Tools → +** — Program:
  `<path-to-test-agent>/bin/run-test-agent.sh`, Arguments: `$ProjectFileDir$`,
  Working directory: `$ProjectFileDir$`. Under Advanced Options, check
  **Synchronize files after execution** so IntelliJ picks up the test files
  the agent just wrote to disk.

## Sample execution

```
$ test-agent --project-root ~/code/inventory-service

10:41:02 INFO agent.git_manager: Created backup branch test-agent-backup-20260713-104102
10:41:02 INFO agent.parser: Scanned src/main/java: 14 classes selected for analysis
10:41:19 INFO agent.runner: Maven clean test jacoco:report finished in 17.2s (exit=0)
10:41:19 INFO agent.coverage: Parsed coverage: 14 classes, overall line=71.4% branch=53.2% method=68.0%
10:41:24 INFO agent.updater: Updated .../UserServiceTest.java with 3 new test method(s)
10:41:26 INFO agent.updater: Updated .../OrderControllerTest.java with 2 new test method(s)
10:41:27 INFO agent.updater: Updated .../UserDaoImplTest.java with 6 new test method(s)
10:41:41 INFO agent.runner: Maven test finished in 14.9s (exit=0)
10:41:58 INFO agent.coverage: Parsed coverage: 14 classes, overall line=92.1% branch=84.3% method=91.0%
10:41:58 INFO agent.git_manager: Added: testFindById_whenUserNotFound_throwsException, testCreate_whenRepositoryThrows_returns500, testFindById_returnsResult_whenFound, ...
10:41:58 INFO agent.git_manager: Modified: UserServiceTest.java, OrderControllerTest.java, UserDaoImplTest.java
10:41:58 INFO agent.main: Report written to inventory-service/test-agent-report.md
10:41:58 INFO agent.main: Done: 14 file(s) analyzed, 3 modified, 11 test(s) added, 0 failure(s)
```

`test-agent-report.md`:

```markdown
# Test Coverage Agent Report — inventory-service

- **Files analyzed:** 14
- **Files modified:** 3
- **Tests added:** 11
- **Execution time:** 56.9s
- **Estimated LLM tokens used:** 6,840
- **Retry count:** 0
- **Backup branch:** `test-agent-backup-20260713-104102`

## Coverage Summary

| Metric | Before | After | Delta |
|---|---|---|---|
| Line | 71.40% | 92.10% | +20.70 pts |
| Branch | 53.20% | 84.30% | +31.10 pts |
| Method | 68.00% | 91.00% | +23.00 pts |

## Per-Class Changes

| Class | Test File | Methods Added | Tokens |
|---|---|---|---|
| com.example.inventory.service.UserService | UserServiceTest.java (updated) | testFindById_whenUserNotFound_throwsException, testFindById_whenIdIsNull_throwsException, testDeleteById_whenRepositoryThrows_propagatesException | 3,920 |
| com.example.inventory.controller.OrderController | OrderControllerTest.java (updated) | testCreate_whenRepositoryThrows_returns500, testGetById_whenNotFound_returns404 | 2,920 |
| com.example.inventory.dao.UserDaoImpl | UserDaoImplTest.java (updated) | testFindById_returnsResult_whenFound, testFindById_whenNotFound, testFindById_throwsDataAccessException_whenQueryFails, testDeleteById_updatesSuccessfully, testDeleteById_noRowsAffected, testDeleteById_throwsDataAccessException_whenUpdateFails | **0** (deterministic, no LLM) |
```

## Sample generated test update

Given `UserService.findById` is uncovered per JaCoCo, and
`UserServiceTest.java` already has one passing test, the agent sends only:

- `findById`'s method body (not the whole class)
- the dependency list to mock (`userRepository: UserRepository`) — constructor-
  or `@Autowired`-injected fields, whichever the class actually uses
- the existing test file (for naming/mocking style)

and splices the result in-place:

```diff
 @ExtendWith(MockitoExtension.class)
 class UserServiceTest {

     @Mock
     private UserRepository userRepository;

     @InjectMocks
     private UserService userService;

     // existing happy-path test, do not touch
     @Test
     void testFindActive_returnsAll() {
         when(userRepository.findAll()).thenReturn(java.util.List.of());
         assertEquals(0, userService.findActive(true).size());
     }
+
+    @Test
+    void testFindById_whenUserNotFound_throwsException() {
+        when(userRepository.findById(1L)).thenReturn(Optional.empty());
+        assertThrows(IllegalArgumentException.class, () -> userService.findById(1L));
+    }
 }
```

Everything above the `+` lines — imports, the existing test, the comment,
the formatting — is untouched.

## DAO/DAOImpl layer: deterministic, zero-LLM tests

For a class that injects `JdbcTemplate`, `NamedParameterJdbcTemplate`, or
`SimpleJdbcCall` (constructor- or `@Autowired`-injected — DAOImpl code is
commonly written with field injection), `agent/dao_generator.py` first tries
to recognize the JDBC call shape in each uncovered method's source:

| Shape | Example | Generates |
|---|---|---|
| `field.query(sql, rowMapper[, args...])` | `List<User> findAll()` | happy path (rows found), empty list, `DataAccessException` |
| `field.queryForObject(sql, rowMapper\|Class, args...)` | `User findById(id)`, `int countByStatus(s)` | happy path, not-found (`EmptyResultDataAccessException`), `DataAccessException` |
| `field.update(sql, args...)` | `int deleteById(id)`, `boolean activate(id)`, `void touch(id)` | success (int/boolean/void-aware), zero-rows-affected, `DataAccessException` |
| `NamedParameterJdbcTemplate` variants of the above | `SqlParameterSource`/`Map` params | same, with the right matcher |

Given `com.example.demo.dao.UserDaoImpl`:

```java
@Override
public User findById(Long id) {
    return jdbcTemplate.queryForObject(
        "SELECT * FROM users WHERE id = ?", new UserRowMapper(), id);
}
```

this is templated directly — no LLM call, no tokens:

```java
@Test
void testFindById_returnsResult_whenFound() {
    User expected = mock(User.class);
    when(jdbcTemplate.queryForObject(anyString(), any(RowMapper.class), any(Object[].class)))
        .thenReturn(expected);

    User result = userDaoImpl.findById(1L);

    assertEquals(expected, result);
    verify(jdbcTemplate).queryForObject(anyString(), any(RowMapper.class), any(Object[].class));
}
```

Anything the templates don't recognize — `batchUpdate`, `SimpleJdbcCall`,
multiple JDBC calls in one method, an unusual return type — is left
`unhandled` and routed to the LLM generator instead of guessing at a
template that might not compile. Set `generation.enable_deterministic_dao:
false` in config to always use the LLM instead.

## Call-chain tracing (Controller → Service → DAO)

Every `MethodInfo` already carries its own source text, so before building
an LLM prompt, `agent/prompts.py` regex-scans each uncovered method for
calls against the class's own dependency fields (`userService.findById(`,
`userRepository.save(`, ...) and includes the real call chain in the
prompt — no extra file reads, no extra LLM tokens, and the LLM is told the
actual downstream method name instead of guessing it. For Controller
classes, the prompt also adds MockMvc-specific guidance: use
`mockMvc.perform(...)`, mock only the directly-injected Service field(s),
and assert HTTP status / response body / `jsonPath` / validation-failure
responses.

## Token optimization

- Only the uncovered method's source + the existing test file are sent per
  generation call — never the whole project, never covered methods.
- Parsed ASTs and coverage reports are cached by content hash
  (`.test_agent_cache/`); a file whose hash hasn't changed since the last run
  is never re-parsed or re-sent.
- If a class has many uncovered methods and the estimated prompt would
  exceed `llm.max_context_tokens`, the generator trims to the
  highest-complexity method for that call rather than sending everything.
- Fully-covered classes never reach the LLM at all.
- DAO/DAOImpl methods with a recognized JdbcTemplate/NamedParameterJdbcTemplate
  shape never reach the LLM either — they're templated in `dao_generator.py`
  for zero tokens; only the unrecognized remainder for that class is sent.
- Call-chain info (which dependency methods a method actually calls) is
  extracted from source already in hand via regex, not a second LLM call.

## Git integration

Before any file is touched, a `test-agent-backup-<timestamp>` branch is
created from the current commit — revert with `git checkout <branch>` if
needed. After changes, added test methods and modified files are diffed and
logged. Auto-commit is opt-in (`git.auto_commit: true`); git integration
itself is optional (`git.enabled: false`, or `--no-git`) and simply skipped
(with a log message) if GitPython isn't installed or the directory isn't a
git repo.

## Design notes / known limitations

- **The Copilot bridge requires VS Code to be running** with the extension
  active and Copilot Chat signed in — the agent is a standalone CLI, but
  `llm.provider: copilot` depends on a live VS Code process for that one
  step (generation). Running the agent headless/in CI requires either
  `llm.provider: anthropic` or a similar bridge to whatever LLM is
  available in that environment; there's no way around this for Copilot
  specifically, since GitHub doesn't expose Copilot Chat over a public API.
- **The model family string is exact-match and unverified by this repo.**
  "GPT-5 mini" as shown in the Copilot Chat picker may not be the literal
  string `vscode.lm` resolves to — GitHub controls that catalog and it can
  change. The bridge's "List Available Models" command is the source of
  truth; `llm.model` in config must match its output exactly.
- **Deterministic DAO templates cover a bounded set of call shapes** — a
  single `query`/`queryForObject`/`update` call per method, with an
  int/boolean/void/List/domain-object return type. `batchUpdate`,
  `SimpleJdbcCall`, `ResultSetExtractor`-based mapping, and methods that
  make multiple JDBC calls fall through to the LLM generator rather than
  risk a template that compiles wrong. Argument values (both for invoking
  the method under test and for stubbed return values) are `mock(Type.class)`
  or a primitive literal, not realistic domain data — good enough for
  branch/return-path coverage, not for testing actual field values.
- **JaCoCo method matching is by name, not full descriptor.** Overloaded
  methods with different coverage status are a rare edge case; decoding JVM
  type descriptors to match source-level generics wasn't worth the added
  complexity for that case.
- **Auto-fix is deterministic for missing imports** (a lookup table of ~40
  common JUnit/Mockito/JDK/Spring symbols). Assertion- or mock-syntax bugs in
  generated code are not auto-repaired via a second LLM call in this version
  — a failing generated test surfaces in the report's Failures section for
  manual review, and the retry loop still gives the deterministic fixer
  `generation.max_retries` attempts to resolve import issues.
- **tree-sitter is preferred, javalang is the tested fallback.** Both
  backends produce the same `ClassInfo` shape; if tree-sitter or its Java
  grammar isn't installed (or fails to load), the agent logs it once and
  uses javalang transparently.
- **LangGraph is optional orchestration sugar**, not a dependency the
  pipeline needs to function — `AgentPipeline.run()` wires the same seven
  step functions into a `StateGraph` when langgraph is importable, otherwise
  calls them directly in order. Same result either way.

## Running the agent's own tests

```bash
cd test-agent
pip install -e ".[dev]"
pytest -q
```

69 tests cover the parser (classification + structural extraction + branch
counting, including field-injected `@Autowired` dependencies, with both the
tree-sitter and javalang backends explicitly exercised — not just whichever
one happens to be installed), `pom_manager.py` (inserting jacoco-maven-plugin
into an existing `<plugins>` block, adding a `<plugins>` block to an
existing `<build>`, adding a full `<build>` block when neither exists,
no-op when already present, and the resulting XML validated well-formed
each time), the JaCoCo
XML parser, the cache, prompt building/response parsing (including
call-chain extraction), the generator (dedup, empty-input short-circuit,
token estimate, provider selection), the `CopilotBridgeLLMClient` against a
real local HTTP server standing in for the VS Code extension (health check,
family mismatch, error payloads, HTTP failures), `dao_generator.py`
(query/queryForObject/update shapes, class-literal vs. RowMapper detection,
int/boolean/void return handling, NamedParameterJdbcTemplate variants,
SimpleJdbcCall/batchUpdate correctly falling through to unhandled, dedup
against existing tests), the updater (brace-matching, surgical splice,
skeleton creation), the Maven failure parser and import auto-fixer, the
report renderer, and full pipeline integration tests (fake Maven + fake LLM
client, real parsing/splicing/coverage-diffing on small on-disk fixture
projects — including one asserting the LLM is never called for a pure
JdbcTemplate DAO class). The VS Code extension itself is TypeScript, built
and type-checked via `npm run compile` (see
`vscode-extension/copilot-test-bridge/`) rather than pytest.
