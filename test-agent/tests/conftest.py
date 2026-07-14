import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.config import AgentConfig

SAMPLE_CONTROLLER_SOURCE = """package com.example.demo.controller;

import com.example.demo.service.UserService;
import com.example.demo.model.User;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.http.ResponseEntity;

@RestController
@RequestMapping("/users")
public class UserController {

    private final UserService userService;

    public UserController(UserService userService) {
        this.userService = userService;
    }

    @GetMapping("/{id}")
    public ResponseEntity<User> findById(@PathVariable Long id) {
        User user = userService.findById(id);
        return ResponseEntity.ok(user);
    }
}
"""

SAMPLE_SERVICE_SOURCE = """package com.example.demo.service;

import com.example.demo.repository.UserRepository;
import com.example.demo.model.User;
import java.util.Optional;
import java.util.List;

@Service
public class UserService {

    private final UserRepository userRepository;

    public UserService(UserRepository userRepository) {
        this.userRepository = userRepository;
    }

    public User findById(Long id) {
        Optional<User> user = userRepository.findById(id);
        if (user.isPresent()) {
            return user.get();
        } else {
            throw new IllegalArgumentException("User not found: " + id);
        }
    }

    public List<User> findActive(boolean includeDisabled) {
        if (includeDisabled) {
            return userRepository.findAll();
        }
        return userRepository.findAllByActiveTrue();
    }
}
"""

SAMPLE_TEST_SOURCE = """package com.example.demo.service;

import com.example.demo.repository.UserRepository;
import com.example.demo.model.User;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.when;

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
}
"""

SAMPLE_DAO_IMPL_SOURCE = """package com.example.demo.dao;

import com.example.demo.model.User;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.jdbc.core.simple.SimpleJdbcCall;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Map;

@Repository
public class UserDaoImpl implements UserDao {

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private NamedParameterJdbcTemplate namedParameterJdbcTemplate;

    @Autowired
    private SimpleJdbcCall simpleJdbcCall;

    @Override
    public List<User> findAll() {
        String sql = "SELECT * FROM users";
        return jdbcTemplate.query(sql, new UserRowMapper());
    }

    @Override
    public User findById(Long id) {
        String sql = "SELECT * FROM users WHERE id = ?";
        return jdbcTemplate.queryForObject(sql, new UserRowMapper(), id);
    }

    @Override
    public int countByStatus(String status) {
        String sql = "SELECT COUNT(*) FROM users WHERE status = ?";
        return jdbcTemplate.queryForObject(sql, Integer.class, status);
    }

    @Override
    public int deleteById(Long id) {
        String sql = "DELETE FROM users WHERE id = ?";
        return jdbcTemplate.update(sql, id);
    }

    @Override
    public boolean activate(Long id) {
        String sql = "UPDATE users SET active = true WHERE id = ?";
        return jdbcTemplate.update(sql, id) > 0;
    }

    @Override
    public void touch(Long id) {
        String sql = "UPDATE users SET last_seen = NOW() WHERE id = ?";
        jdbcTemplate.update(sql, id);
    }

    @Override
    public List<User> findByStatus(String status) {
        MapSqlParameterSource params = new MapSqlParameterSource().addValue("status", status);
        return namedParameterJdbcTemplate.query("SELECT * FROM users WHERE status = :status", params, new UserRowMapper());
    }

    @Override
    public int updateStatus(Long id, String status) {
        MapSqlParameterSource params = new MapSqlParameterSource().addValue("id", id).addValue("status", status);
        return namedParameterJdbcTemplate.update("UPDATE users SET status = :status WHERE id = :id", params);
    }

    @Override
    public Map<String, Object> callStoredProc(Long id) {
        return simpleJdbcCall.execute(new MapSqlParameterSource().addValue("id", id));
    }
}
"""

SAMPLE_JACOCO_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<report name="demo">
  <package name="com/example/demo/service">
    <class name="com/example/demo/service/UserService">
      <method name="findById" desc="(Ljava/lang/Long;)Lcom/example/demo/model/User;" line="17">
        <counter type="INSTRUCTION" missed="10" covered="0"/>
        <counter type="BRANCH" missed="2" covered="0"/>
        <counter type="LINE" missed="4" covered="0"/>
        <counter type="METHOD" missed="1" covered="0"/>
      </method>
      <method name="findActive" desc="(Z)Ljava/util/List;" line="26">
        <counter type="INSTRUCTION" missed="0" covered="8"/>
        <counter type="BRANCH" missed="0" covered="2"/>
        <counter type="LINE" missed="0" covered="4"/>
        <counter type="METHOD" missed="0" covered="1"/>
      </method>
      <counter type="INSTRUCTION" missed="10" covered="8"/>
      <counter type="BRANCH" missed="2" covered="2"/>
      <counter type="LINE" missed="4" covered="4"/>
      <counter type="METHOD" missed="1" covered="1"/>
      <counter type="CLASS" missed="0" covered="1"/>
    </class>
    <sourcefile name="UserService.java">
      <line nr="17" mi="2" ci="0" mb="0" cb="0"/>
      <line nr="18" mi="2" ci="0" mb="2" cb="0"/>
      <line nr="26" mi="0" ci="2" mb="0" cb="0"/>
      <line nr="27" mi="0" ci="2" mb="2" cb="2"/>
    </sourcefile>
    <counter type="INSTRUCTION" missed="10" covered="8"/>
    <counter type="BRANCH" missed="2" covered="2"/>
    <counter type="LINE" missed="4" covered="4"/>
    <counter type="METHOD" missed="1" covered="1"/>
    <counter type="CLASS" missed="0" covered="1"/>
  </package>
  <counter type="INSTRUCTION" missed="10" covered="8"/>
  <counter type="BRANCH" missed="2" covered="2"/>
  <counter type="LINE" missed="4" covered="4"/>
  <counter type="METHOD" missed="1" covered="1"/>
  <counter type="CLASS" missed="0" covered="1"/>
</report>
"""

SAMPLE_JACOCO_XML_FULLY_COVERED = SAMPLE_JACOCO_XML.replace(
    '<counter type="INSTRUCTION" missed="10" covered="0"/>', '<counter type="INSTRUCTION" missed="0" covered="10"/>'
).replace('<counter type="BRANCH" missed="2" covered="0"/>', '<counter type="BRANCH" missed="0" covered="2"/>').replace(
    '<counter type="LINE" missed="4" covered="0"/>', '<counter type="LINE" missed="0" covered="4"/>'
).replace('<counter type="METHOD" missed="1" covered="0"/>', '<counter type="METHOD" missed="0" covered="1"/>').replace(
    '<counter type="INSTRUCTION" missed="10" covered="8"/>', '<counter type="INSTRUCTION" missed="0" covered="18"/>'
).replace('<counter type="BRANCH" missed="2" covered="2"/>', '<counter type="BRANCH" missed="0" covered="4"/>').replace(
    '<counter type="LINE" missed="4" covered="4"/>', '<counter type="LINE" missed="0" covered="8"/>'
).replace('<counter type="METHOD" missed="1" covered="1"/>', '<counter type="METHOD" missed="0" covered="2"/>').replace(
    '<line nr="17" mi="2" ci="0" mb="0" cb="0"/>', '<line nr="17" mi="0" ci="2" mb="0" cb="0"/>'
).replace('<line nr="18" mi="2" ci="0" mb="2" cb="0"/>', '<line nr="18" mi="0" ci="2" mb="2" cb="0"/>')


@pytest.fixture
def demo_project(tmp_path: Path) -> Path:
    """Builds a minimal fake Spring Boot project on disk: one @Service class
    with a matching test class, and jacoco.xml showing one uncovered method."""
    root = tmp_path / "demo_project"
    main_dir = root / "src/main/java/com/example/demo/service"
    test_dir = root / "src/test/java/com/example/demo/service"
    jacoco_dir = root / "target/site/jacoco"
    main_dir.mkdir(parents=True)
    test_dir.mkdir(parents=True)
    jacoco_dir.mkdir(parents=True)

    (main_dir / "UserService.java").write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    (test_dir / "UserServiceTest.java").write_text(SAMPLE_TEST_SOURCE, encoding="utf-8")
    (jacoco_dir / "jacoco.xml").write_text(SAMPLE_JACOCO_XML, encoding="utf-8")
    return root


@pytest.fixture
def agent_config(demo_project: Path) -> AgentConfig:
    config = AgentConfig.load()
    config.raw["project"]["root"] = str(demo_project)
    config.raw["git"]["enabled"] = False
    return config


SAMPLE_DAO_JACOCO_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<report name="demo">
  <package name="com/example/demo/dao">
    <class name="com/example/demo/dao/UserDaoImpl">
      <method name="findAll" desc="()Ljava/util/List;" line="23">
        <counter type="METHOD" missed="1" covered="0"/>
      </method>
      <method name="findById" desc="(Ljava/lang/Long;)Lcom/example/demo/model/User;" line="29">
        <counter type="METHOD" missed="1" covered="0"/>
      </method>
      <counter type="INSTRUCTION" missed="10" covered="0"/>
      <counter type="BRANCH" missed="0" covered="0"/>
      <counter type="LINE" missed="6" covered="0"/>
      <counter type="METHOD" missed="2" covered="0"/>
      <counter type="CLASS" missed="1" covered="0"/>
    </class>
  </package>
  <counter type="INSTRUCTION" missed="10" covered="0"/>
  <counter type="BRANCH" missed="0" covered="0"/>
  <counter type="LINE" missed="6" covered="0"/>
  <counter type="METHOD" missed="2" covered="0"/>
  <counter type="CLASS" missed="1" covered="0"/>
</report>
"""


@pytest.fixture
def demo_dao_project(tmp_path: Path) -> Path:
    """Builds a fake project with one JdbcTemplate-backed DAOImpl and no
    existing test class, with jacoco.xml showing two uncovered methods."""
    root = tmp_path / "demo_dao_project"
    main_dir = root / "src/main/java/com/example/demo/dao"
    jacoco_dir = root / "target/site/jacoco"
    main_dir.mkdir(parents=True)
    jacoco_dir.mkdir(parents=True)

    (main_dir / "UserDaoImpl.java").write_text(SAMPLE_DAO_IMPL_SOURCE, encoding="utf-8")
    (jacoco_dir / "jacoco.xml").write_text(SAMPLE_DAO_JACOCO_XML, encoding="utf-8")
    return root


@pytest.fixture
def dao_agent_config(demo_dao_project: Path) -> AgentConfig:
    config = AgentConfig.load()
    config.raw["project"]["root"] = str(demo_dao_project)
    config.raw["git"]["enabled"] = False
    return config


class FakeLLMClient:
    """Canned LLMClient for tests — returns a fixed missing-import + one
    test method per call, regardless of prompt content."""

    def __init__(self, response: str | None = None):
        self.calls: list[str] = []
        self._response = response or (
            "// === IMPORTS START ===\n"
            "import static org.junit.jupiter.api.Assertions.assertThrows;\n"
            "// === IMPORTS END ===\n\n"
            "// === TEST METHOD START: testFindById_whenUserNotFound_throwsException ===\n"
            "@Test\n"
            "void testFindById_whenUserNotFound_throwsException() {\n"
            "    when(userRepository.findById(1L)).thenReturn(Optional.empty());\n"
            "    assertThrows(IllegalArgumentException.class, () -> userService.findById(1L));\n"
            "}\n"
            "// === TEST METHOD END ===\n"
        )

    def complete(self, system: str, user: str, max_tokens: int, temperature: float) -> str:
        self.calls.append(user)
        return self._response


import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class FakeCopilotBridgeHandler(BaseHTTPRequestHandler):
    """Stands in for vscode-extension/copilot-test-bridge/ over real HTTP,
    so client tests exercise the actual wire format rather than a mock."""

    family = "gpt-5-mini"
    generate_response: dict = {
        "text": "// === TEST METHOD START: testFoo ===\n@Test\nvoid testFoo() {}\n// === TEST METHOD END ===\n",
        "family": "gpt-5-mini",
        "model": "copilot-gpt-5-mini",
        "vendor": "copilot",
    }
    generate_status = 200
    last_request_body: dict = {}

    def log_message(self, fmt, *args):  # silence test output
        pass

    def do_GET(self):
        if self.path == "/v1/health":
            self._send_json(200, {"status": "ok", "vendor": "copilot", "family": self.family})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).last_request_body = body
        if self.path == "/v1/generate":
            self._send_json(self.generate_status, self.generate_response)
        else:
            self._send_json(404, {"error": "not found"})

    def _send_json(self, status: int, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def fake_bridge():
    FakeCopilotBridgeHandler.family = "gpt-5-mini"
    FakeCopilotBridgeHandler.generate_status = 200
    FakeCopilotBridgeHandler.generate_response = {
        "text": "// === TEST METHOD START: testFoo ===\n@Test\nvoid testFoo() {}\n// === TEST METHOD END ===\n",
        "family": "gpt-5-mini",
        "model": "copilot-gpt-5-mini",
        "vendor": "copilot",
    }
    server = HTTPServer(("127.0.0.1", 0), FakeCopilotBridgeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        thread.join()
