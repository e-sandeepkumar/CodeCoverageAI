from pathlib import Path

from agent.dao_generator import DeterministicDaoTestGenerator
from agent.models import ClassType, TestClassInfo
from agent.parser import JavaParser
from tests.conftest import SAMPLE_DAO_IMPL_SOURCE, SAMPLE_SERVICE_SOURCE


def _parse_dao(tmp_path: Path):
    path = tmp_path / "UserDaoImpl.java"
    path.write_text(SAMPLE_DAO_IMPL_SOURCE, encoding="utf-8")
    return JavaParser().parse(path, ClassType.REPOSITORY)


def _empty_test_info() -> TestClassInfo:
    return TestClassInfo(file_path="UserDaoImplTest.java", exists=False)


def test_applies_to_true_for_jdbc_dao(tmp_path):
    class_info = _parse_dao(tmp_path)
    assert DeterministicDaoTestGenerator().applies_to(class_info) is True


def test_applies_to_false_for_non_dao_service(tmp_path):
    path = tmp_path / "UserService.java"
    path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    class_info = JavaParser().parse(path, ClassType.SERVICE)
    assert DeterministicDaoTestGenerator().applies_to(class_info) is False


def test_query_list_shape_no_extra_args(tmp_path):
    class_info = _parse_dao(tmp_path)
    methods, imports, unhandled = DeterministicDaoTestGenerator().generate(class_info, _empty_test_info(), ["findAll"])

    assert "findAll" not in unhandled
    names = {m.name for m in methods}
    assert names == {
        "testFindAll_returnsList_whenRowsFound",
        "testFindAll_returnsEmptyList_whenNoRowsFound",
        "testFindAll_throwsDataAccessException_whenQueryFails",
    }
    happy = next(m for m in methods if m.name == "testFindAll_returnsList_whenRowsFound")
    assert "jdbcTemplate.query(anyString(), any(RowMapper.class))" in happy.code
    assert "any(Object[].class)" not in happy.code  # 2-arg call site, no vararg matcher needed
    assert "mock(User.class)" in happy.code
    assert "com.example.demo.model.User" in imports


def test_query_object_shape_with_vararg_and_rowmapper(tmp_path):
    class_info = _parse_dao(tmp_path)
    methods, _, unhandled = DeterministicDaoTestGenerator().generate(class_info, _empty_test_info(), ["findById"])

    assert "findById" not in unhandled
    happy = next(m for m in methods if m.name == "testFindById_returnsResult_whenFound")
    assert "queryForObject(anyString(), any(RowMapper.class), any(Object[].class))" in happy.code
    not_found = next(m for m in methods if m.name == "testFindById_whenNotFound")
    assert "EmptyResultDataAccessException" in not_found.code
    assert "assertThrows(EmptyResultDataAccessException.class" in not_found.code


def test_query_object_shape_with_class_literal(tmp_path):
    class_info = _parse_dao(tmp_path)
    methods, imports, unhandled = DeterministicDaoTestGenerator().generate(class_info, _empty_test_info(), ["countByStatus"])

    assert "countByStatus" not in unhandled
    happy = next(m for m in methods if m.name == "testCountByStatus_returnsResult_whenFound")
    assert "eq(Integer.class)" in happy.code
    assert "int expected = 1;" in happy.code
    assert "static org.mockito.ArgumentMatchers.eq" in imports


def test_update_shape_int_return(tmp_path):
    class_info = _parse_dao(tmp_path)
    methods, _, unhandled = DeterministicDaoTestGenerator().generate(class_info, _empty_test_info(), ["deleteById"])

    assert "deleteById" not in unhandled
    names = {m.name for m in methods}
    assert names == {
        "testDeleteById_updatesSuccessfully",
        "testDeleteById_noRowsAffected",
        "testDeleteById_throwsDataAccessException_whenUpdateFails",
    }
    happy = next(m for m in methods if m.name == "testDeleteById_updatesSuccessfully")
    assert "assertEquals(1, result);" in happy.code
    assert "jdbcTemplate.update(anyString(), any(Object[].class))" in happy.code


def test_update_shape_boolean_return(tmp_path):
    class_info = _parse_dao(tmp_path)
    methods, _, unhandled = DeterministicDaoTestGenerator().generate(class_info, _empty_test_info(), ["activate"])

    assert "activate" not in unhandled
    happy = next(m for m in methods if m.name == "testActivate_updatesSuccessfully")
    assert "assertTrue(result);" in happy.code
    no_rows = next(m for m in methods if m.name == "testActivate_noRowsAffected")
    assert "assertFalse(result);" in no_rows.code


def test_update_shape_void_return_has_no_return_assertion_but_verifies(tmp_path):
    class_info = _parse_dao(tmp_path)
    methods, _, unhandled = DeterministicDaoTestGenerator().generate(class_info, _empty_test_info(), ["touch"])

    assert "touch" not in unhandled
    names = {m.name for m in methods}
    assert "testTouch_noRowsAffected" not in names  # not meaningful for void
    happy = next(m for m in methods if m.name == "testTouch_updatesSuccessfully")
    assert "verify(jdbcTemplate).update(anyString(), any(Object[].class));" in happy.code


def test_named_parameter_query_and_update_shapes(tmp_path):
    class_info = _parse_dao(tmp_path)
    methods, imports, unhandled = DeterministicDaoTestGenerator().generate(
        class_info, _empty_test_info(), ["findByStatus", "updateStatus"]
    )

    assert not unhandled
    query_happy = next(m for m in methods if m.name == "testFindByStatus_returnsList_whenRowsFound")
    assert "namedParameterJdbcTemplate.query(anyString(), any(RowMapper.class)" in query_happy.code
    update_happy = next(m for m in methods if m.name == "testUpdateStatus_updatesSuccessfully")
    assert "namedParameterJdbcTemplate.update(anyString(), any(SqlParameterSource.class))" in update_happy.code
    assert "org.springframework.jdbc.core.namedparam.SqlParameterSource" in imports


def test_simple_jdbc_call_is_unhandled_and_routed_to_llm(tmp_path):
    class_info = _parse_dao(tmp_path)
    methods, _, unhandled = DeterministicDaoTestGenerator().generate(class_info, _empty_test_info(), ["callStoredProc"])

    assert unhandled == ["callStoredProc"]
    assert methods == []


def test_dedupes_against_existing_test_method_names(tmp_path):
    class_info = _parse_dao(tmp_path)
    existing = TestClassInfo(
        file_path="x",
        exists=True,
        existing_test_method_names=("testFindAll_returnsList_whenRowsFound",),
    )
    methods, _, unhandled = DeterministicDaoTestGenerator().generate(class_info, existing, ["findAll"])

    assert "findAll" not in unhandled
    names = {m.name for m in methods}
    assert "testFindAll_returnsList_whenRowsFound" not in names
    assert names == {
        "testFindAll_returnsEmptyList_whenNoRowsFound",
        "testFindAll_throwsDataAccessException_whenQueryFails",
    }


def test_uses_inject_mocks_field_from_existing_test_class(tmp_path):
    class_info = _parse_dao(tmp_path)
    existing = TestClassInfo(file_path="x", exists=True, inject_mocks_field="dao")
    methods, _, _ = DeterministicDaoTestGenerator().generate(class_info, existing, ["deleteById"])

    happy = next(m for m in methods if m.name == "testDeleteById_updatesSuccessfully")
    assert "dao.deleteById(1L)" in happy.code


def test_returns_all_uncovered_as_unhandled_when_no_jdbc_dependency(tmp_path):
    path = tmp_path / "UserService.java"
    path.write_text(SAMPLE_SERVICE_SOURCE, encoding="utf-8")
    class_info = JavaParser().parse(path, ClassType.SERVICE)

    methods, imports, unhandled = DeterministicDaoTestGenerator().generate(class_info, _empty_test_info(), ["findById", "findActive"])

    assert methods == [] and imports == []
    assert unhandled == ["findById", "findActive"]
