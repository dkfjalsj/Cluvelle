import logging
from typing import Any

import pytest
from agent_fakes import ScriptedChatModel, finish_message
from api_helpers import api_client, read_sse, wait_finished

from app.agent.execution import MAX_LOG_MESSAGE_LENGTH
from app.agent.runner import (
    InvestigationStreamError,
    run_investigation,
    run_investigation_stream,
)
from app.services.investigation_runs import InvestigationRunStore

# 검증 대상 사건 ID
CASE_ID = "CASE-001"
# 키 형식의 가짜 값 (실제 키 아님)
FAKE_KEY = "AIza" + "B" * 35
# 키가 들어 있는 가짜 예외 메시지
SECRET_MESSAGE = f"403 forbidden for url ?key={FAKE_KEY} (api key {FAKE_KEY})"
# 기존 사용자용 오류 문구
USER_ERROR = "AI 모델 호출에 실패했습니다. (RuntimeError)"


# WARNING 로그 목록
# caplog에 쌓인 기록 중 WARNING 수준 기록만 골라 반환하는 함수
def warnings_of(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    # WARNING만
    return [record for record in caplog.records if record.levelno == logging.WARNING]


# 수사관 노드 실패 로그 테스트
# 수사관 노드에서 LLM이 예외를 던지면 수사 ID·사건·노드·예외 종류·가린 메시지가 1줄로 남는지 확인하는 함수
def test_investigator_failure_logs_masked_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    # 첫 호출부터 예외
    model = ScriptedChatModel(error=RuntimeError(SECRET_MESSAGE))
    state = run_investigation_stream(
        CASE_ID, model, on_event=lambda event: None, investigation_id="run-123"
    )
    # 로그 1줄, 필드 포함, 키 가림
    records = warnings_of(caplog)
    assert len(records) == 1
    text = records[0].getMessage()
    assert records[0].name == "app.agent.graph"
    assert text.startswith("LLM 호출 실패: ")
    assert "investigation_id=run-123" in text
    assert f"case_id={CASE_ID}" in text
    assert "node=investigator" in text
    assert "error_type=RuntimeError" in text
    assert FAKE_KEY not in text
    assert "key=***" in text
    # 상태의 오류 값은 기존 형식 그대로
    assert state["error"] == (
        "RuntimeError: 403 forbidden for url ?key=*** (api key ***)"
    )


# 보고서 노드 실패 로그 테스트
# 보고서 노드에서 LLM이 예외를 던지면 node=report로 1줄 남고 수사 ID가 없으면 "-"인지 확인하는 함수
def test_report_failure_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    # 바로 수사 종료 후 보고서 단계에서 예외
    model = ScriptedChatModel(
        responses=[finish_message()], reports=[RuntimeError(SECRET_MESSAGE)]
    )
    state = dict(run_investigation(CASE_ID, model))
    # 로그 1줄
    records = warnings_of(caplog)
    assert len(records) == 1
    text = records[0].getMessage()
    assert records[0].name == "app.agent.report_nodes"
    assert "investigation_id=-" in text
    assert "node=report" in text
    assert FAKE_KEY not in text
    assert state["status"] == "failed"


# 계획 노드 실패 로그 테스트
# 고정 계획형 planner에서 LLM이 예외를 던지면 node=planner로 1줄 남는지 확인하는 함수
def test_planner_failure_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    # 계획 요청에서 예외
    model = ScriptedChatModel(plans=[ValueError(SECRET_MESSAGE)])
    run_investigation(CASE_ID, model, mode="fixed")
    # 로그 1줄
    records = warnings_of(caplog)
    assert len(records) == 1
    text = records[0].getMessage()
    assert records[0].name == "app.agent.fixed_graph"
    assert "node=planner" in text
    assert "error_type=ValueError" in text
    assert FAKE_KEY not in text


# 메시지 길이 제한 테스트
# 긴 예외 메시지는 가린 뒤 500자로 잘려 남는지 확인하는 함수
def test_long_message_truncated_after_masking(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    # 키가 앞에 있고 전체가 500자를 넘는 메시지
    long_message = f"{FAKE_KEY} " + "x" * 1000
    model = ScriptedChatModel(error=RuntimeError(long_message))
    run_investigation_stream(CASE_ID, model, on_event=lambda event: None)
    # message= 뒤의 내용이 정확히 500자, 키는 가려짐
    text = warnings_of(caplog)[0].getMessage()
    logged = text.split("message=", 1)[1]
    assert len(logged) == MAX_LOG_MESSAGE_LENGTH
    assert logged.startswith("*** x")
    assert FAKE_KEY not in text


# 실행 관리 그래프 예외 로그 테스트
# 실행 함수가 그래프 예외를 던지면 원래 예외 종류·메시지로 node=- 로그가 1줄 남는지 확인하는 함수
def test_run_store_logs_stream_error_cause(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)

    # 그래프 예외를 던지는 실행 함수
    # 원래 예외를 감싼 InvestigationStreamError를 던지는 함수
    def runner(case_id: str, llm: Any, on_event: Any, **kwargs: Any) -> Any:
        # 원래 예외를 원인으로 연결
        try:
            raise KeyError(SECRET_MESSAGE)
        except KeyError as cause:
            raise InvestigationStreamError({}, "사용자용 문장") from cause  # type: ignore[arg-type]

    store = InvestigationRunStore(runner=runner)
    run = store.start(CASE_ID, None)  # type: ignore[arg-type]
    wait_finished(run)
    # 로그 1줄
    records = warnings_of(caplog)
    assert len(records) == 1
    text = records[0].getMessage()
    assert records[0].name == "app.services.investigation_runs"
    assert text.startswith("수사 실행 실패: ")
    assert f"investigation_id={run.investigation_id}" in text
    assert "node=-" in text
    assert "error_type=KeyError" in text
    assert FAKE_KEY not in text
    # 사용자용 문장은 그대로
    assert run.error == "사용자용 문장"


# 실행 관리 그래프 밖 예외 로그 테스트
# 실행 함수가 일반 예외를 던지면 그 예외 종류로 node=- 로그가 1줄 남고 사용자 문장은 그대로인지 확인하는 함수
def test_run_store_logs_unexpected_error(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)

    # 일반 예외를 던지는 실행 함수
    # 그래프 밖 예외를 흉내 내는 함수
    def runner(case_id: str, llm: Any, on_event: Any, **kwargs: Any) -> Any:
        # 바로 예외
        raise OSError(SECRET_MESSAGE)

    store = InvestigationRunStore(runner=runner)
    run = store.start(CASE_ID, None)  # type: ignore[arg-type]
    wait_finished(run)
    # 로그 1줄과 기존 사용자 문장
    records = warnings_of(caplog)
    assert len(records) == 1
    text = records[0].getMessage()
    assert "error_type=OSError" in text
    assert FAKE_KEY not in text
    assert run.error == "수사 실행 중 오류가 발생했습니다. (OSError)"


# API 오류 문구 유지 테스트
# API로 수사 중 LLM이 예외를 던지면 result.error는 기존 문구이고 로그에 그 수사 ID가 남는지 확인하는 함수
def test_api_result_error_unchanged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)

    # 예외를 던지는 모델 생성
    # 호출할 때마다 첫 호출부터 예외인 새 모델을 만드는 함수
    def factory() -> ScriptedChatModel:
        # 새 모델 반환
        return ScriptedChatModel(error=RuntimeError(SECRET_MESSAGE))

    with api_client(model_factory=factory) as client:
        run_id = client.post("/api/investigations", json={"case_id": CASE_ID}).json()[
            "investigation_id"
        ]
        read_sse(client, f"/api/investigations/{run_id}/events")
        result = client.get(f"/api/investigations/{run_id}/result").json()
    # 사용자용 문구 그대로, 키 노출 없음
    assert result["error"] == USER_ERROR
    assert FAKE_KEY not in str(result)
    # 로그 1줄에 수사 ID
    records = warnings_of(caplog)
    assert len(records) == 1
    assert f"investigation_id={run_id}" in records[0].getMessage()
